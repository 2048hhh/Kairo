"""Kairo shared concurrency-safe storage layer (Desktop Calendar & Agent Report Board).

Pure Python stdlib module shared by:
- Desktop UI (`app.py`)
- Read-only external schedule sync & inbox ingestion (`kairo_sync.py`)
- Zero-MCP one-line report CLI (`kairo_report.py`)

Guarantees:
- Cross-process exclusive file locking (Windows `msvcrt.locking`) + in-process RLock.
- Atomic write via PID-unique temporary file + `fsync` + `os.replace`.
- 100% backward compatibility with V1 `schedule_data.json` (`done: bool` synced with `status`).
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Iterator
import uuid

if os.name == "nt":
    import msvcrt
else:
    import fcntl

APP_DIR = Path(__file__).resolve().parent
DEFAULT_DATA_FILE = APP_DIR / "schedule_data.json"
WINDOW_TITLE = "Kairo"

PANEL_W, PANEL_H = 456, 624
DEFAULT_GLASS_COLOR = "#141826"
DEFAULT_GLASS_OPACITY = 35
DEFAULT_FROST_BLUR = False
DEFAULT_LANGUAGE = "zh-CN"
DEFAULT_CLOSE_ACTION = "ask"
DEFAULT_ALWAYS_ON_TOP = True
DEFAULT_SYNC_SOURCES = {
    "antigravity": True,
    "dsh": True,
    "inbox": True,
}

VALID_STATUSES = ("pending", "running", "done", "failed")
MAX_LOG_EXCERPT_CHARS = 2000
MAX_LOG_FILES = 100

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

_PROCESS_LOCKS_GUARD = threading.Lock()
_PROCESS_LOCKS: dict[str, threading.RLock] = {}


def _get_thread_lock(path: Path) -> threading.RLock:
    key = str(path.resolve()).lower()
    with _PROCESS_LOCKS_GUARD:
        lock = _PROCESS_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _PROCESS_LOCKS[key] = lock
        return lock


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def today_iso() -> str:
    return date.today().isoformat()


def validate_date_str(date_str: str) -> str:
    s = (date_str or "").strip()
    if not _DATE_RE.match(s):
        raise ValueError(f"Invalid date format (expected YYYY-MM-DD): {date_str!r}")
    date.fromisoformat(s)
    return s


def validate_time_str(time_str: str | None) -> str:
    s = (time_str or "").strip()
    if not s:
        return ""
    if not _TIME_RE.match(s):
        raise ValueError(f"Invalid time format (expected HH:MM): {time_str!r}")
    return s


def validate_status(status: str) -> str:
    s = (status or "").strip().lower()
    if s not in VALID_STATUSES:
        raise ValueError(f"Invalid status {status!r}; expected one of {VALID_STATUSES}")
    return s


@contextmanager
def file_lock(data_file: Path = DEFAULT_DATA_FILE, timeout: float = 5.0) -> Iterator[None]:
    """Acquire both an in-process RLock and a cross-process OS file lock."""
    data_path = Path(data_file)
    data_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = data_path.with_name(data_path.name + ".lock")
    tlock = _get_thread_lock(lock_path)

    with tlock:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR)
        try:
            if os.fstat(fd).st_size == 0:
                os.lseek(fd, 0, os.SEEK_SET)
                os.write(fd, b"0")

            deadline = time.monotonic() + max(0.2, float(timeout))
            delay = 0.005
            while True:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    if os.name == "nt":
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    else:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Timed out waiting for lock: {lock_path}")
                    time.sleep(delay)
                    delay = min(0.05, delay * 1.5)
            try:
                yield
            finally:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    if os.name == "nt":
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            os.close(fd)


def normalize_task(task: dict[str, Any]) -> dict[str, Any]:
    """Ensure task has V2 status/source fields while keeping V1 `done` synchronized."""
    if not isinstance(task, dict):
        return {
            "id": f"task-{uuid.uuid4().hex[:8]}",
            "title": "",
            "note": "",
            "done": False,
            "status": "pending",
            "source": "manual",
            "links": [],
        }

    if not task.get("id"):
        task["id"] = f"task-{uuid.uuid4().hex[:8]}"
    task.setdefault("title", "")
    task.setdefault("note", "")
    if not isinstance(task.get("links"), list):
        task["links"] = []

    raw_status = str(task.get("status") or "").strip().lower()
    if raw_status in VALID_STATUSES:
        status = raw_status
    elif raw_status == "missed":
        status = "pending"
    else:
        status = "done" if bool(task.get("done", False)) else "pending"

    task["status"] = status
    task["done"] = (status == "done")

    raw_source = str(task.get("source") or "").strip().lower()
    if raw_source in ("manual", "agent"):
        source = raw_source
    elif isinstance(task.get("agent"), dict) and any(task["agent"].values()):
        source = "agent"
    else:
        source = "manual"
    task["source"] = source

    raw_time = task.get("time")
    if not raw_time and isinstance(task.get("agent"), dict):
        raw_time = task["agent"].get("scheduled_time", "")
    clean_time = ""
    if isinstance(raw_time, str) and _TIME_RE.match(raw_time.strip()):
        clean_time = raw_time.strip()
    task["time"] = clean_time

    if isinstance(task.get("agent"), dict):
        ag = task["agent"]
        ag.setdefault("agent_name", "")
        ag["scheduled_time"] = clean_time
        for legacy_key in ("auto_run", "command", "cwd", "timeout_sec"):
            ag.pop(legacy_key, None)

    return task


def normalize_long_term(item: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(item, dict):
        return {
            "id": f"lt-{uuid.uuid4().hex[:8]}",
            "title": "",
            "note": "",
            "done": False,
            "status": "pending",
            "schedule_type": "range",
            "completed_dates": [],
            "date_statuses": {},
            "links": [],
        }
    if not item.get("id"):
        item["id"] = f"lt-{uuid.uuid4().hex[:8]}"
    item.setdefault("title", "")
    item.setdefault("note", "")
    if not isinstance(item.get("links"), list):
        item["links"] = []
    if not isinstance(item.get("completed_dates"), list):
        item["completed_dates"] = []
    if not isinstance(item.get("date_statuses"), dict):
        item["date_statuses"] = {}

    raw_status = str(item.get("status") or "").strip().lower()
    if raw_status in VALID_STATUSES:
        status = raw_status
    else:
        status = "done" if bool(item.get("done", False)) else "pending"
    item["status"] = status
    item["done"] = (status == "done")

    # Keep completed_dates and date_statuses aligned
    comp_set = {d for d in item["completed_dates"] if isinstance(d, str) and _DATE_RE.match(d)}
    for d, info in list(item["date_statuses"].items()):
        if not isinstance(info, dict):
            continue
        st = str(info.get("status") or "").strip().lower()
        if st == "done":
            comp_set.add(d)
        elif st in VALID_STATUSES and d in comp_set:
            comp_set.discard(d)
    item["completed_dates"] = sorted(comp_set)
    return item


def normalize_data(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        data = {}
    if not isinstance(data.get("days"), dict):
        data["days"] = {}
    if not isinstance(data.get("long_term"), list):
        data["long_term"] = []

    meta = data.setdefault("meta", {})
    meta["app_name"] = WINDOW_TITLE
    meta.setdefault("version", 2)
    meta.setdefault("revision", 1)
    meta.setdefault("updated_at", now_iso())
    meta.setdefault("pin_expanded", False)
    meta.setdefault("long_term_open", True)
    meta.setdefault("glass_color", DEFAULT_GLASS_COLOR)
    meta.setdefault("glass_opacity", DEFAULT_GLASS_OPACITY)
    meta.setdefault("frost_blur", DEFAULT_FROST_BLUR)
    meta.setdefault("language", DEFAULT_LANGUAGE)
    meta.setdefault("close_action", DEFAULT_CLOSE_ACTION)
    meta.setdefault("always_on_top", DEFAULT_ALWAYS_ON_TOP)
    meta.setdefault("panel_width", PANEL_W)
    meta.setdefault("panel_height", PANEL_H)
    for legacy_meta in ("automation_enabled", "runner_grace_minutes", "runner_default_timeout"):
        meta.pop(legacy_meta, None)
    raw_sync = meta.get("sync_sources")
    if not isinstance(raw_sync, dict):
        raw_sync = {}
    meta["sync_sources"] = {
        "antigravity": bool(raw_sync.get("antigravity", DEFAULT_SYNC_SOURCES["antigravity"])),
        "dsh": bool(raw_sync.get("dsh", DEFAULT_SYNC_SOURCES["dsh"])),
        "inbox": bool(raw_sync.get("inbox", DEFAULT_SYNC_SOURCES["inbox"])),
    }

    for dkey, day_obj in list(data["days"].items()):
        if not isinstance(day_obj, dict):
            data["days"][dkey] = {"tag": "", "tag_type": "normal", "title": "", "tasks": []}
            continue
        tasks = day_obj.get("tasks")
        if not isinstance(tasks, list):
            day_obj["tasks"] = []
        else:
            day_obj["tasks"] = [normalize_task(t) for t in tasks]

    data["long_term"] = [normalize_long_term(it) for it in data["long_term"]]
    return data


def _build_initial_data() -> dict[str, Any]:
    try:
        from default_schedule import build_default_schedule
        data = build_default_schedule()
    except Exception:
        data = {"meta": {}, "long_term": [], "days": {}}
    return normalize_data(data)


def _read_unlocked(data_file: Path, create_if_missing: bool = True) -> dict[str, Any]:
    if data_file.exists():
        try:
            raw = json.loads(data_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and "days" in raw:
                return normalize_data(raw)
        except Exception:
            pass
    data = _build_initial_data()
    if create_if_missing:
        _write_unlocked(data, data_file)
    return data


def _write_unlocked(data: dict[str, Any], data_file: Path) -> int:
    data = normalize_data(data)
    meta = data["meta"]
    cur_rev = int(meta.get("revision") or 0)
    new_rev = cur_rev + 1
    meta["revision"] = new_rev
    meta["updated_at"] = now_iso()

    data_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_name = f"{data_file.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    tmp_path = data_file.with_name(tmp_name)
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    delay = 0.01
    for attempt in range(10):
        try:
            os.replace(tmp_path, data_file)
            break
        except PermissionError:
            if attempt == 9:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
            time.sleep(delay)
            delay = min(0.08, delay * 1.5)
    return new_rev


def read_data(data_file: Path = DEFAULT_DATA_FILE, create_if_missing: bool = True) -> dict[str, Any]:
    with file_lock(data_file):
        return _read_unlocked(Path(data_file), create_if_missing=create_if_missing)


def write_data(data: dict[str, Any], data_file: Path = DEFAULT_DATA_FILE) -> int:
    with file_lock(data_file):
        return _write_unlocked(data, Path(data_file))


def mutate_data(
    mutator: Callable[[dict[str, Any]], tuple[bool, Any]],
    data_file: Path = DEFAULT_DATA_FILE,
) -> tuple[dict[str, Any], Any]:
    """Run a locked read-modify-write transaction.

    `mutator(data)` returns `(should_save, result)`.
    """
    path = Path(data_file)
    with file_lock(path):
        data = _read_unlocked(path, create_if_missing=True)
        should_save, result = mutator(data)
        if should_save:
            _write_unlocked(data, path)
        return data, result


def _merge_external_agent_updates(disk_data: dict[str, Any], incoming_data: dict[str, Any]) -> dict[str, Any]:
    """Preserve fresher external Agent task additions/run updates when UI saves on a stale revision."""
    merged = normalize_data(incoming_data)
    disk = normalize_data(disk_data)

    # Index incoming task IDs across all days
    incoming_index: dict[str, dict[str, Any]] = {}
    for day_obj in merged["days"].values():
        for t in day_obj.get("tasks", []):
            incoming_index[t["id"]] = t

    for dkey, disk_day in disk["days"].items():
        for disk_t in disk_day.get("tasks", []):
            tid = disk_t["id"]
            if tid not in incoming_index:
                # Keep externally added agent tasks if UI hadn't seen them yet
                if disk_t.get("source") == "agent":
                    target_day = merged["days"].setdefault(
                        dkey,
                        {
                            "tag": disk_day.get("tag", ""),
                            "tag_type": disk_day.get("tag_type", "normal"),
                            "title": disk_day.get("title", ""),
                            "tasks": [],
                        },
                    )
                    target_day["tasks"].append(disk_t)
                    incoming_index[tid] = disk_t
            else:
                inc_t = incoming_index[tid]
                disk_run = disk_t.get("last_run") or {}
                inc_run = inc_t.get("last_run") or {}
                disk_ts = str(disk_run.get("finished_at") or disk_run.get("started_at") or "")
                inc_ts = str(inc_run.get("finished_at") or inc_run.get("started_at") or "")
                if disk_ts and disk_ts > inc_ts:
                    inc_t["last_run"] = disk_t["last_run"]
                    inc_t["status"] = disk_t["status"]
                    inc_t["done"] = disk_t["done"]

    merged["meta"]["revision"] = max(
        int(merged["meta"].get("revision") or 0),
        int(disk["meta"].get("revision") or 0),
    )
    return merged


def save_ui_snapshot(
    new_data: dict[str, Any],
    data_file: Path = DEFAULT_DATA_FILE,
    base_revision: int | None = None,
) -> tuple[dict[str, Any], int]:
    """Save full UI state with conflict-aware merge if an external Agent wrote concurrently."""
    path = Path(data_file)
    with file_lock(path):
        disk = _read_unlocked(path, create_if_missing=False)
        disk_rev = int(disk.get("meta", {}).get("revision") or 0)
        if base_revision is not None and disk_rev > int(base_revision):
            to_save = _merge_external_agent_updates(disk, new_data)
        else:
            to_save = normalize_data(new_data)
            to_save["meta"]["revision"] = disk_rev
        new_rev = _write_unlocked(to_save, path)
        return to_save, new_rev


def make_log_excerpt(log_text: str, status: str) -> str:
    text = (log_text or "").strip()
    if len(text) <= MAX_LOG_EXCERPT_CHARS:
        return text
    if status == "failed":
        # Keep the tail where stack traces / errors usually appear
        return "...(truncated)\n" + text[-(MAX_LOG_EXCERPT_CHARS - 16):]
    return text[: MAX_LOG_EXCERPT_CHARS - 16] + "\n...(truncated)"


def write_run_log(
    run_id: str,
    log_text: str,
    data_file: Path = DEFAULT_DATA_FILE,
) -> str:
    """Persist full execution log under `logs/<run_id>.log` and rotate old logs."""
    logs_dir = Path(data_file).parent / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    safe_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", run_id).strip("._") or f"run-{uuid.uuid4().hex[:8]}"
    log_path = logs_dir / f"{safe_id}.log"
    log_path.write_text(log_text, encoding="utf-8", errors="replace")

    try:
        entries = sorted(
            logs_dir.glob("*.log"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for stale in entries[MAX_LOG_FILES:]:
            try:
                stale.unlink()
            except OSError:
                pass
    except OSError:
        pass

    return f"logs/{log_path.name}"


def resolve_log_path(log_file: str, data_file: Path = DEFAULT_DATA_FILE) -> Path | None:
    if not log_file:
        return None
    base = Path(data_file).parent.resolve()
    candidate = (base / log_file).resolve()
    try:
        candidate.relative_to(base)
    except ValueError:
        return None
    return candidate


def _does_long_term_match_date(item: dict[str, Any], date_str: str) -> bool:
    st = item.get("schedule_type") or "range"
    if st == "dates":
        return date_str in (item.get("dates") or [])
    start_d = item.get("start_date") or ""
    end_d = item.get("end_date") or item.get("deadline") or ""
    if start_d and date_str < start_d:
        return False
    if end_d and date_str > end_d:
        return False
    if st == "weekdays":
        wds = item.get("weekdays") or []
        if not wds:
            return False
        # JS getDay(): 0=Sun .. 6=Sat ; Python weekday(): 0=Mon..6=Sun -> (py+1)%7
        js_day = (date.fromisoformat(date_str).weekday() + 1) % 7
        return js_day in wds
    return bool(start_d or end_d)


def _find_task_in_data(
    data: dict[str, Any], task_id: str, date_str: str | None = None
) -> tuple[str | None, int, dict[str, Any] | None]:
    days = data.get("days", {})
    if date_str:
        day_obj = days.get(date_str)
        if isinstance(day_obj, dict):
            for idx, t in enumerate(day_obj.get("tasks", [])):
                if t.get("id") == task_id:
                    return date_str, idx, t
    for dkey, day_obj in days.items():
        if not isinstance(day_obj, dict):
            continue
        for idx, t in enumerate(day_obj.get("tasks", [])):
            if t.get("id") == task_id:
                return dkey, idx, t
    return None, -1, None


def list_tasks(
    data_file: Path = DEFAULT_DATA_FILE,
    date_str: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    status: str | None = None,
    agent_only: bool = False,
    include_long_term: bool = True,
) -> dict[str, Any]:
    if date_str:
        date_str = validate_date_str(date_str)
    if date_from:
        date_from = validate_date_str(date_from)
    if date_to:
        date_to = validate_date_str(date_to)
    if status:
        status = validate_status(status)

    data = read_data(data_file)
    matched: list[dict[str, Any]] = []

    for dkey in sorted(data.get("days", {}).keys()):
        if date_str and dkey != date_str:
            continue
        if date_from and dkey < date_from:
            continue
        if date_to and dkey > date_to:
            continue
        day_obj = data["days"][dkey]
        for t in day_obj.get("tasks", []):
            if agent_only and t.get("source") != "agent":
                continue
            if status and t.get("status") != status:
                continue
            item = dict(t)
            item["date"] = dkey
            item["day_title"] = day_obj.get("title", "")
            matched.append(item)

    matched.sort(key=lambda x: (x.get("date", ""), 0 if x.get("time") else 1, x.get("time") or ""))

    long_term_matches: list[dict[str, Any]] = []
    if include_long_term and not agent_only:
        for lt in data.get("long_term", []):
            if date_str and not _does_long_term_match_date(lt, date_str):
                continue
            lt_copy = dict(lt)
            if date_str:
                ds_info = (lt.get("date_statuses") or {}).get(date_str)
                if isinstance(ds_info, dict) and ds_info.get("status") in VALID_STATUSES:
                    day_st = ds_info["status"]
                else:
                    day_st = "done" if date_str in (lt.get("completed_dates") or []) else "pending"
                lt_copy["date_status"] = day_st
                if status and day_st != status:
                    continue
            elif status and lt.get("status") != status:
                continue
            long_term_matches.append(lt_copy)

    return {
        "revision": data["meta"]["revision"],
        "updated_at": data["meta"]["updated_at"],
        "count": len(matched),
        "tasks": matched,
        "long_term": long_term_matches,
    }


def get_task(
    data_file: Path = DEFAULT_DATA_FILE,
    task_id: str = "",
    date_str: str | None = None,
    include_full_log: bool = True,
) -> dict[str, Any] | None:
    if date_str:
        date_str = validate_date_str(date_str)
    data = read_data(data_file)
    dkey, _, task = _find_task_in_data(data, task_id, date_str)
    if task is None or dkey is None:
        return None
    res = dict(task)
    res["date"] = dkey
    if include_full_log:
        lr = res.get("last_run") or {}
        lf = lr.get("log_file")
        if lf:
            p = resolve_log_path(lf, data_file)
            if p and p.exists():
                try:
                    res["full_log"] = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    pass
    return res


def add_task(
    data_file: Path = DEFAULT_DATA_FILE,
    date_str: str = "",
    title: str = "",
    note: str = "",
    time_str: str = "",
    links: list[dict[str, str]] | None = None,
    source: str = "manual",
    agent: dict[str, Any] | None = None,
    task_id: str | None = None,
    status: str = "pending",
) -> dict[str, Any]:
    dkey = validate_date_str(date_str or today_iso())
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Task title cannot be empty")
    clean_status = validate_status(status)
    ag_in = agent if isinstance(agent, dict) else {}
    clean_time = validate_time_str(time_str or ag_in.get("scheduled_time"))
    has_agent_props = any(
        ag_in.get(k) for k in ("agent_name", "sync_source", "external_id")
    )
    clean_source = "agent" if (source == "agent" or has_agent_props) else "manual"

    clean_links: list[dict[str, str]] = []
    for lk in (links or []):
        if not isinstance(lk, dict):
            continue
        tgt = str(lk.get("target") or "").strip()
        if not tgt:
            continue
        lbl = str(lk.get("label") or tgt).strip()
        ltype = str(lk.get("type") or ("url" if tgt.lower().startswith(("http://", "https://")) else "file"))
        clean_links.append({"type": ltype, "label": lbl, "target": tgt})

    clean_agent: dict[str, Any] | None = None
    if clean_source == "agent":
        clean_agent = {
            "agent_name": str(ag_in.get("agent_name") or "Agent").strip(),
            "scheduled_time": clean_time,
        }
        for opt_k in ("sync_source", "external_id", "sync_key", "cadence", "last_delivered_at"):
            if ag_in.get(opt_k):
                clean_agent[opt_k] = str(ag_in[opt_k]).strip()

    def _mut(data: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        day_obj = data["days"].setdefault(
            dkey,
            {"tag": "Agent" if clean_source == "agent" else "计划", "tag_type": "accent" if clean_source == "agent" else "normal", "title": "", "tasks": []},
        )
        tid = (task_id or "").strip() or f"{'ag' if clean_source == 'agent' else 't'}-{dkey.replace('-', '')}-{uuid.uuid4().hex[:6]}"
        new_task: dict[str, Any] = {
            "id": tid,
            "title": clean_title,
            "note": (note or "").strip(),
            "time": clean_time,
            "done": (clean_status == "done"),
            "status": clean_status,
            "source": clean_source,
            "links": clean_links,
        }
        if clean_agent is not None:
            new_task["agent"] = clean_agent
        day_obj.setdefault("tasks", []).append(normalize_task(new_task))
        return True, {"date": dkey, "task": new_task}

    data, result = mutate_data(_mut, data_file=data_file)
    result["revision"] = data["meta"]["revision"]
    return result


def update_task(
    data_file: Path = DEFAULT_DATA_FILE,
    task_id: str = "",
    date_str: str | None = None,
    title: str | None = None,
    note: str | None = None,
    time_str: str | None = None,
    links: list[dict[str, str]] | None = None,
    source: str | None = None,
    agent_patch: dict[str, Any] | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    if date_str:
        date_str = validate_date_str(date_str)
    clean_time: str | None = None
    if time_str is not None:
        clean_time = validate_time_str(time_str)
    clean_status = validate_status(status) if status is not None else None

    def _mut(data: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        found_date, _, task = _find_task_in_data(data, task_id, date_str)
        if task is None or found_date is None:
            raise KeyError(f"Task not found: {task_id}")

        if title is not None:
            tval = title.strip()
            if not tval:
                raise ValueError("Task title cannot be empty")
            task["title"] = tval
        if note is not None:
            task["note"] = note.strip()
        if clean_time is not None:
            task["time"] = clean_time
            if isinstance(task.get("agent"), dict):
                task["agent"]["scheduled_time"] = clean_time
        if links is not None:
            clean_links: list[dict[str, str]] = []
            for lk in links:
                if not isinstance(lk, dict):
                    continue
                tgt = str(lk.get("target") or "").strip()
                if not tgt:
                    continue
                lbl = str(lk.get("label") or tgt).strip()
                ltype = str(lk.get("type") or ("url" if tgt.lower().startswith(("http://", "https://")) else "file"))
                clean_links.append({"type": ltype, "label": lbl, "target": tgt})
            task["links"] = clean_links
        if clean_status is not None:
            task["status"] = clean_status
            task["done"] = (clean_status == "done")
        if source in ("manual", "agent"):
            task["source"] = source
        if isinstance(agent_patch, dict):
            ag = task.setdefault(
                "agent",
                {
                    "agent_name": "Agent",
                    "scheduled_time": task.get("time", ""),
                },
            )
            if "agent_name" in agent_patch:
                ag["agent_name"] = str(agent_patch["agent_name"] or "").strip() or "Agent"
            if "scheduled_time" in agent_patch:
                st = validate_time_str(agent_patch["scheduled_time"])
                ag["scheduled_time"] = st
                task["time"] = st
            for opt_k in ("sync_source", "external_id", "sync_key", "cadence", "last_delivered_at"):
                if opt_k in agent_patch:
                    val = str(agent_patch[opt_k] or "").strip()
                    if val:
                        ag[opt_k] = val
                    else:
                        ag.pop(opt_k, None)
            if source != "manual":
                task["source"] = "agent"

        normalize_task(task)
        return True, {"date": found_date, "task": dict(task)}

    data, result = mutate_data(_mut, data_file=data_file)
    result["revision"] = data["meta"]["revision"]
    return result


def update_meta(
    data_file: Path = DEFAULT_DATA_FILE,
    patch: dict[str, Any] | None = None,
) -> dict[str, Any]:
    patch = patch if isinstance(patch, dict) else {}

    def _mut(data: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        meta = data.setdefault("meta", {})
        for k, v in patch.items():
            meta[k] = v
        return True, {"meta": dict(meta)}

    data, result = mutate_data(_mut, data_file=data_file)
    result["revision"] = data["meta"]["revision"]
    return result


def set_task_status(
    data_file: Path = DEFAULT_DATA_FILE,
    task_id: str = "",
    status: str = "done",
    date_str: str | None = None,
    summary: str | None = None,
    log: str | None = None,
    exit_code: int | None = None,
    duration_ms: int | None = None,
    triggered_by: str | None = None,
    started_at: str | None = None,
    finished_at: str | None = None,
    clear_retry: bool = True,
) -> dict[str, Any]:
    clean_status = validate_status(status)
    if date_str:
        date_str = validate_date_str(date_str)

    now_ts = now_iso()
    has_run_meta = any(
        v is not None for v in (summary, log, exit_code, duration_ms, triggered_by, started_at, finished_at)
    ) or clean_status in ("running", "failed")

    run_id = f"run-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
    saved_log_file = ""
    if log and log.strip():
        saved_log_file = write_run_log(run_id, log, data_file=data_file)

    def _mut(data: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        found_date, _, task = _find_task_in_data(data, task_id, date_str)
        if task is None or found_date is None:
            raise KeyError(f"Task not found: {task_id}")

        task["status"] = clean_status
        task["done"] = (clean_status == "done")
        if clear_retry and clean_status in ("running", "done"):
            task.pop("retry_requested_at", None)

        if has_run_meta:
            prev_run = task.get("last_run") if isinstance(task.get("last_run"), dict) else {}
            lr: dict[str, Any] = {
                "run_id": run_id if clean_status != "running" or not prev_run.get("run_id") else prev_run["run_id"],
                "started_at": started_at or (now_ts if clean_status == "running" else prev_run.get("started_at") or now_ts),
                "finished_at": finished_at if finished_at is not None else ("" if clean_status == "running" else now_ts),
                "duration_ms": duration_ms if duration_ms is not None else prev_run.get("duration_ms"),
                "exit_code": exit_code if exit_code is not None else (0 if clean_status == "done" and triggered_by else prev_run.get("exit_code")),
                "summary": summary if summary is not None else (prev_run.get("summary", "") if clean_status == "running" else ""),
                "log_excerpt": make_log_excerpt(log, clean_status) if log is not None else prev_run.get("log_excerpt", ""),
                "log_file": saved_log_file or prev_run.get("log_file", ""),
                "triggered_by": triggered_by or prev_run.get("triggered_by", ""),
            }
            # Compute duration if transitioning from running -> finished
            if clean_status != "running" and lr.get("duration_ms") is None and lr.get("started_at") and lr.get("finished_at"):
                try:
                    t0 = datetime.fromisoformat(lr["started_at"])
                    t1 = datetime.fromisoformat(lr["finished_at"])
                    lr["duration_ms"] = max(0, int((t1 - t0).total_seconds() * 1000))
                except Exception:
                    pass
            task["last_run"] = lr
            if triggered_by and task.get("source") != "agent":
                task["source"] = "agent"
                task.setdefault("agent", {
                    "agent_name": str(triggered_by).split(":")[-1] or "Agent",
                    "scheduled_time": task.get("time", ""),
                })

        return True, {"date": found_date, "task": dict(task)}

    data, result = mutate_data(_mut, data_file=data_file)
    result["revision"] = data["meta"]["revision"]
    return result


def postpone_task(
    data_file: Path = DEFAULT_DATA_FILE,
    task_id: str = "",
    target_date: str = "",
    from_date: str | None = None,
) -> dict[str, Any]:
    to_key = validate_date_str(target_date)
    if from_date:
        from_date = validate_date_str(from_date)

    def _mut(data: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        found_date, idx, task = _find_task_in_data(data, task_id, from_date)
        if task is None or found_date is None:
            raise KeyError(f"Task not found: {task_id}")
        if found_date == to_key:
            return False, {"from_date": found_date, "to_date": to_key, "task": dict(task)}
        moved = data["days"][found_date]["tasks"].pop(idx)
        dst = data["days"].setdefault(
            to_key,
            {"tag": "计划", "tag_type": "normal", "title": "", "tasks": []},
        )
        dst.setdefault("tasks", []).append(moved)
        return True, {"from_date": found_date, "to_date": to_key, "task": dict(moved)}

    data, result = mutate_data(_mut, data_file=data_file)
    result["revision"] = data["meta"]["revision"]
    return result


def request_retry(
    data_file: Path = DEFAULT_DATA_FILE,
    task_id: str = "",
    date_str: str | None = None,
) -> dict[str, Any]:
    if date_str:
        date_str = validate_date_str(date_str)

    def _mut(data: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        found_date, _, task = _find_task_in_data(data, task_id, date_str)
        if task is None or found_date is None:
            raise KeyError(f"Task not found: {task_id}")
        task["retry_requested_at"] = now_iso()
        return True, {"date": found_date, "task": dict(task)}

    data, result = mutate_data(_mut, data_file=data_file)
    result["revision"] = data["meta"]["revision"]
    return result


def list_pending_retries(data_file: Path = DEFAULT_DATA_FILE) -> dict[str, Any]:
    data = read_data(data_file)
    items: list[dict[str, Any]] = []
    for dkey in sorted(data.get("days", {}).keys()):
        for t in data["days"][dkey].get("tasks", []):
            if t.get("retry_requested_at"):
                row = dict(t)
                row["date"] = dkey
                items.append(row)
    return {
        "revision": data["meta"]["revision"],
        "count": len(items),
        "tasks": items,
    }


def set_long_term_date_status(
    data_file: Path = DEFAULT_DATA_FILE,
    lt_id: str = "",
    date_str: str = "",
    status: str = "done",
    summary: str | None = None,
    log: str | None = None,
    exit_code: int | None = None,
    triggered_by: str | None = None,
) -> dict[str, Any]:
    dkey = validate_date_str(date_str or today_iso())
    clean_status = validate_status(status)
    run_id = f"run-lt-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
    saved_log_file = write_run_log(run_id, log, data_file=data_file) if (log and log.strip()) else ""

    def _mut(data: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        target = None
        for item in data.get("long_term", []):
            if item.get("id") == lt_id:
                target = item
                break
        if target is None:
            raise KeyError(f"Long-term task not found: {lt_id}")

        comp = set(target.get("completed_dates") or [])
        ds = target.setdefault("date_statuses", {})
        if clean_status == "done":
            comp.add(dkey)
        else:
            comp.discard(dkey)
        target["completed_dates"] = sorted(comp)

        entry: dict[str, Any] = {"status": clean_status, "updated_at": now_iso()}
        if any(v is not None for v in (summary, log, exit_code, triggered_by)):
            entry["last_run"] = {
                "run_id": run_id,
                "finished_at": now_iso(),
                "exit_code": exit_code,
                "summary": summary or "",
                "log_excerpt": make_log_excerpt(log or "", clean_status),
                "log_file": saved_log_file,
                "triggered_by": triggered_by or "",
            }
        if clean_status == "pending" and "last_run" not in entry:
            ds.pop(dkey, None)
        else:
            ds[dkey] = entry
        return True, {"date": dkey, "long_term": dict(target)}

    data, result = mutate_data(_mut, data_file=data_file)
    result["revision"] = data["meta"]["revision"]
    return result


def _time_to_minutes(hhmm: str) -> int | None:
    if not hhmm or not _TIME_RE.match(hhmm):
        return None
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _clean_links_list(links: list[dict[str, str]] | None) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for lk in (links or []):
        if not isinstance(lk, dict):
            continue
        tgt = str(lk.get("target") or "").strip()
        if not tgt:
            continue
        lbl = str(lk.get("label") or tgt).strip()
        ltype = str(lk.get("type") or ("url" if tgt.lower().startswith(("http://", "https://")) else "file"))
        out.append({"type": ltype, "label": lbl, "target": tgt})
    return out


def report_run(
    data_file: Path = DEFAULT_DATA_FILE,
    title: str = "",
    status: str = "done",
    tool: str = "",
    summary: str = "",
    log: str = "",
    date_str: str = "",
    time_str: str = "",
    task_id: str = "",
    external_id: str = "",
    exit_code: int | None = None,
    duration_ms: int | None = None,
    links: list[dict[str, str]] | None = None,
    note: str = "",
    triggered_by: str = "",
) -> dict[str, Any]:
    """Zero-MCP upsert report: update a matching scheduled/existing task or create a new report card."""
    clean_status = validate_status(status)
    dkey = validate_date_str(date_str or today_iso())
    clean_time = validate_time_str(time_str) if time_str else ""
    clean_title = (title or "").strip()
    clean_tool = (tool or "").strip()
    clean_ext = (external_id or "").strip()
    clean_tid = (task_id or "").strip()
    if not clean_title and not clean_tid and not clean_ext:
        raise ValueError("Report requires at least one of title, task_id, or external_id")

    now_ts = now_iso()
    now_hhmm = datetime.now().strftime("%H:%M")
    ref_mins = _time_to_minutes(clean_time or now_hhmm) or 0
    run_id = f"run-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
    saved_log_file = write_run_log(run_id, log, data_file=data_file) if (log and log.strip()) else ""
    new_links = _clean_links_list(links)
    trig = (triggered_by or "").strip() or (f"report:{clean_tool}" if clean_tool else "report:agent")

    def _mut(data: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        matched_date: str | None = None
        matched_task: dict[str, Any] | None = None

        # 1. Exact task_id match
        if clean_tid:
            fd, _, ft = _find_task_in_data(data, clean_tid, dkey if date_str else None)
            if ft is not None and fd is not None:
                matched_date, matched_task = fd, ft

        day_obj = data["days"].get(dkey)
        day_tasks = day_obj.get("tasks", []) if isinstance(day_obj, dict) else []

        # 2. Match by external_id on target date (closest time slot if multiple per day)
        if matched_task is None and clean_ext and day_tasks:
            candidates = [
                t for t in day_tasks
                if isinstance(t.get("agent"), dict) and str(t["agent"].get("external_id") or "") == clean_ext
            ]
            if candidates:
                def _score(t: dict[str, Any]) -> tuple[int, int]:
                    st = t.get("status", "pending")
                    st_rank = 0 if st in ("running", "pending") else 1
                    tm = _time_to_minutes(t.get("time", ""))
                    dist = abs(tm - ref_mins) if tm is not None else 9999
                    return (st_rank, dist)
                candidates.sort(key=_score)
                matched_date, matched_task = dkey, candidates[0]

        # 3. Match by normalized title on target date
        if matched_task is None and clean_title and day_tasks:
            norm_target = clean_title.lower()
            candidates = [
                t for t in day_tasks
                if str(t.get("title") or "").strip().lower() == norm_target
            ]
            if candidates:
                def _score_title(t: dict[str, Any]) -> tuple[int, int, int]:
                    src_rank = 0 if t.get("source") == "agent" else 1
                    st = t.get("status", "pending")
                    st_rank = 0 if st in ("running", "pending") else 1
                    tm = _time_to_minutes(t.get("time", ""))
                    dist = abs(tm - ref_mins) if tm is not None else 9999
                    return (src_rank, st_rank, dist)
                candidates.sort(key=_score_title)
                matched_date, matched_task = dkey, candidates[0]

        created = False
        if matched_task is None:
            created = True
            matched_date = dkey
            target_day = data["days"].setdefault(
                dkey,
                {"tag": "Agent", "tag_type": "accent", "title": "", "tasks": []},
            )
            tid = clean_tid or f"rep-{dkey.replace('-', '')}-{uuid.uuid4().hex[:6]}"
            eff_time = clean_time or now_hhmm
            ag_obj: dict[str, Any] = {
                "agent_name": clean_tool or "Agent",
                "scheduled_time": eff_time,
            }
            if clean_ext:
                ag_obj["external_id"] = clean_ext
            matched_task = normalize_task({
                "id": tid,
                "title": clean_title or clean_ext or tid,
                "note": (note or "").strip(),
                "time": eff_time,
                "done": (clean_status == "done"),
                "status": clean_status,
                "source": "agent",
                "links": list(new_links),
                "agent": ag_obj,
            })
            target_day.setdefault("tasks", []).append(matched_task)
        else:
            if clean_title and not matched_task.get("title"):
                matched_task["title"] = clean_title
            if note and not matched_task.get("note"):
                matched_task["note"] = note.strip()
            if clean_time and not matched_task.get("time"):
                matched_task["time"] = clean_time
            if new_links:
                existing_targets = {str(lk.get("target") or "") for lk in matched_task.get("links", [])}
                for lk in new_links:
                    if lk["target"] not in existing_targets:
                        matched_task.setdefault("links", []).append(lk)
                        existing_targets.add(lk["target"])
            matched_task["source"] = "agent"
            ag_obj = matched_task.setdefault("agent", {"agent_name": clean_tool or "Agent", "scheduled_time": matched_task.get("time", "")})
            if clean_tool and not ag_obj.get("agent_name"):
                ag_obj["agent_name"] = clean_tool
            if clean_ext and not ag_obj.get("external_id"):
                ag_obj["external_id"] = clean_ext

        matched_task["status"] = clean_status
        matched_task["done"] = (clean_status == "done")
        if clean_status in ("running", "done"):
            matched_task.pop("retry_requested_at", None)

        prev_run = matched_task.get("last_run") if isinstance(matched_task.get("last_run"), dict) else {}
        lr: dict[str, Any] = {
            "run_id": run_id if clean_status != "running" or not prev_run.get("run_id") else prev_run["run_id"],
            "started_at": now_ts if clean_status == "running" else (prev_run.get("started_at") or now_ts),
            "finished_at": "" if clean_status == "running" else now_ts,
            "duration_ms": duration_ms if duration_ms is not None else prev_run.get("duration_ms"),
            "exit_code": exit_code if exit_code is not None else (0 if clean_status == "done" else (1 if clean_status == "failed" else prev_run.get("exit_code"))),
            "summary": summary.strip() if summary else (prev_run.get("summary", "") if clean_status == "running" else ""),
            "log_excerpt": make_log_excerpt(log, clean_status) if log else prev_run.get("log_excerpt", ""),
            "log_file": saved_log_file or prev_run.get("log_file", ""),
            "triggered_by": trig,
        }
        if clean_status != "running" and lr.get("duration_ms") is None and lr.get("started_at") and lr.get("finished_at"):
            try:
                t0 = datetime.fromisoformat(lr["started_at"])
                t1 = datetime.fromisoformat(lr["finished_at"])
                lr["duration_ms"] = max(0, int((t1 - t0).total_seconds() * 1000))
            except Exception:
                pass
        matched_task["last_run"] = lr
        normalize_task(matched_task)
        return True, {"date": matched_date, "created": created, "task": dict(matched_task)}

    data, result = mutate_data(_mut, data_file=data_file)
    result["revision"] = data["meta"]["revision"]
    return result
