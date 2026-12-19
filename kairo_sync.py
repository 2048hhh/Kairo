"""Kairo Read-Only External Schedule Sync & Zero-MCP Inbox Ingestion.

Pure Python stdlib module (zero third-party dependencies, zero MCP, zero local ports):
1. Read-only discovery of local Agent scheduled automations:
   - Antigravity: `~/.gemini/config/sidecars/*/sidecar.json` (`builtin == "schedule"`)
   - DeepSeek Harness (DSH): `~/.dsh/storages/schedule.json` (`status == "active"`)
2. Drop-in JSON Inbox ingestion (`<kairo_dir>/inbox/*.json`):
   - Any Agent or script writes a small JSON file into `inbox/` to report status
     (`done` / `failed` / `running`), summary, duration, links, and optional log.
   - Kairo matches it to the corresponding scheduled card (or creates a new card)
     and archives the processed drop file under `inbox/processed/`.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import threading
from typing import Any, Callable

import kairo_store as store

SYNC_WINDOW_DAYS = 14
MAX_SLOTS_PER_DAY = 4
MAX_PROCESSED_FILES = 50
MAX_ERROR_FILES = 20

_RRULE_WEEKDAY_MAP = {
    "MO": 0,
    "TU": 1,
    "WE": 2,
    "TH": 3,
    "FR": 4,
    "SA": 5,
    "SU": 6,
}


def default_antigravity_sidecars_dir() -> Path:
    return Path.home() / ".gemini" / "config" / "sidecars"


def default_dsh_schedule_file() -> Path:
    return Path.home() / ".dsh" / "storages" / "schedule.json"


def global_kairo_dir() -> Path:
    return Path.home() / ".kairo"


def global_inbox_dir() -> Path:
    return global_kairo_dir() / "inbox"


def write_runtime_pointer(
    data_file: Path = store.DEFAULT_DATA_FILE,
    app_dir: Path | None = None,
    python_exe: str = "",
    pointer_file: Path | None = None,
) -> Path:
    """Write `~/.kairo/runtime.json` so any universal Skill/script can locate Kairo on any PC."""
    app_root = Path(app_dir) if app_dir is not None else Path(data_file).parent
    pfile = Path(pointer_file) if pointer_file is not None else (global_kairo_dir() / "runtime.json")
    pfile.parent.mkdir(parents=True, exist_ok=True)
    ensure_inbox_dir(data_file)
    global_inbox_dir().mkdir(parents=True, exist_ok=True)
    payload = {
        "app_dir": str(app_root),
        "data_file": str(Path(data_file)),
        "inbox_dir": str(inbox_dir_for(data_file)),
        "global_inbox_dir": str(global_inbox_dir()),
        "report_cli": str(app_root / "kairo_report.py"),
        "python": python_exe or "",
        "updated_at": store.now_iso(),
    }
    tmp = pfile.with_name(f"{pfile.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.replace(tmp, pfile)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    return pfile


def inbox_dir_for(data_file: Path = store.DEFAULT_DATA_FILE) -> Path:
    return Path(data_file).parent / "inbox"


def ensure_inbox_dir(data_file: Path = store.DEFAULT_DATA_FILE) -> Path:
    d = inbox_dir_for(data_file)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _parse_cron_field(expr: str, min_v: int, max_v: int, is_dow: bool = False) -> set[int]:
    """Parse a standard 5-field cron component into a set of matching ints."""
    out: set[int] = set()
    raw = (expr or "*").strip()
    if not raw:
        return set(range(min_v, max_v + 1))

    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        step = 1
        if "/" in part:
            base, step_str = part.split("/", 1)
            try:
                step = max(1, int(step_str))
            except ValueError:
                continue
        else:
            base = part

        if base == "*":
            lo, hi = min_v, max_v
        elif "-" in base:
            a, b = base.split("-", 1)
            try:
                lo, hi = int(a), int(b)
            except ValueError:
                continue
        else:
            try:
                val = int(base)
                lo = hi = val
            except ValueError:
                continue

        if is_dow:
            for v in range(lo, hi + 1, step):
                if v == 7:
                    out.add(0)
                elif 0 <= v <= 6:
                    out.add(v)
        else:
            for v in range(max(min_v, lo), min(max_v, hi) + 1, step):
                out.add(v)
    return out


def _cron_matches_date(d: date, dom_expr: str, mon_expr: str, dow_expr: str) -> bool:
    months = _parse_cron_field(mon_expr, 1, 12)
    if d.month not in months:
        return False

    dom_restricted = (dom_expr or "*").strip() not in ("*", "?")
    dow_restricted = (dow_expr or "*").strip() not in ("*", "?")

    doms = _parse_cron_field(dom_expr, 1, 31)
    # Standard cron dow: 0=Sun, 1=Mon .. 6=Sat ; Python weekday(): 0=Mon..6=Sun
    cron_dow = (d.weekday() + 1) % 7
    dows = _parse_cron_field(dow_expr, 0, 7, is_dow=True)

    dom_ok = d.day in doms
    dow_ok = cron_dow in dows

    if dom_restricted and dow_restricted:
        return dom_ok or dow_ok
    if dom_restricted:
        return dom_ok
    if dow_restricted:
        return dow_ok
    return True


def _strip_cron_tz_prefix(cron_arg: str) -> str:
    s = (cron_arg or "").strip()
    while s.startswith(("CRON_TZ=", "TZ=")):
        parts = s.split(None, 1)
        s = parts[1].strip() if len(parts) > 1 else ""
    return s


def _expand_cron_window(cron_arg: str, start_day: date, days: int) -> list[tuple[str, str, str]]:
    """Return list of (YYYY-MM-DD, HH:MM, cadence_hint) occurrences inside window."""
    expr = _strip_cron_tz_prefix(cron_arg)
    fields = expr.split()
    if len(fields) != 5:
        return []
    min_e, hr_e, dom_e, mon_e, dow_e = fields
    mins = sorted(_parse_cron_field(min_e, 0, 59))
    hrs = sorted(_parse_cron_field(hr_e, 0, 23))
    if not mins or not hrs:
        return []

    day_slots = [f"{h:02d}:{m:02d}" for h in hrs for m in mins]
    results: list[tuple[str, str, str]] = []
    for offset in range(days):
        d = start_day + timedelta(days=offset)
        if not _cron_matches_date(d, dom_e, mon_e, dow_e):
            continue
        dkey = d.isoformat()
        if len(day_slots) > MAX_SLOTS_PER_DAY:
            cadence = f"×{len(day_slots)}/day"
            results.append((dkey, day_slots[0], cadence))
        else:
            for hhmm in day_slots:
                results.append((dkey, hhmm, ""))
    return results


def _shorten_note(text: str, max_len: int = 120) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip())
    if len(s) <= max_len:
        return s
    return s[: max_len - 1].rstrip() + "…"


def discover_antigravity_schedules(
    sidecars_dir: Path | None = None,
    start_day: date | None = None,
    window_days: int = SYNC_WINDOW_DAYS,
) -> tuple[list[dict[str, Any]], int, bool]:
    """Read Antigravity scheduled sidecars (read-only).

    Returns `(occurrences, active_rule_count, source_detected)`.
    """
    sdir = Path(sidecars_dir) if sidecars_dir is not None else default_antigravity_sidecars_dir()
    if not sdir.exists() or not sdir.is_dir():
        return [], 0, False

    base_day = start_day or date.today()
    occurrences: list[dict[str, Any]] = []
    rule_count = 0

    try:
        children = sorted(sdir.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return [], 0, False

    for child in children:
        if not child.is_dir():
            continue
        cfg_path = child / "sidecar.json"
        if not cfg_path.exists():
            continue
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(cfg, dict):
            continue
        if str(cfg.get("builtin") or "").strip().lower() != "schedule":
            continue
        if cfg.get("disabled") is True or cfg.get("enabled") is False:
            continue

        args = cfg.get("args")
        if not isinstance(args, list) or not args or not isinstance(args[0], str):
            continue
        cron_arg = args[0]
        ext_id = child.name
        title = str(cfg.get("display_name") or ext_id).strip()
        desc = _shorten_note(str(cfg.get("description") or ""))

        slots = _expand_cron_window(cron_arg, base_day, window_days)
        if not slots:
            continue
        rule_count += 1
        for dkey, hhmm, cadence in slots:
            occurrences.append({
                "date": dkey,
                "time": hhmm,
                "title": title,
                "note": desc,
                "sync_source": "antigravity",
                "agent_name": "Antigravity",
                "external_id": ext_id,
                "sync_key": f"ag:{ext_id}:{dkey}:{hhmm}",
                "cadence": cadence,
                "last_delivered_at": "",
            })

    return occurrences, rule_count, True


def _parse_iso_to_local(iso_str: str) -> datetime | None:
    s = (iso_str or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is not None:
            return dt.astimezone()
        return dt
    except ValueError:
        return None


def _expand_dsh_rrule(rrule_text: str, start_day: date, days: int) -> list[tuple[str, str, str]]:
    """Parse common DSH RRULE strings (DAILY/WEEKLY/MONTHLY with BYHOUR/BYMINUTE/BYDAY)."""
    dtstart_h, dtstart_m = 9, 0
    rrule_line = ""
    for raw_line in (rrule_text or "").splitlines():
        line = raw_line.strip()
        if line.startswith("DTSTART"):
            m = re.search(r"T(\d{2})(\d{2})", line)
            if m:
                dtstart_h, dtstart_m = int(m.group(1)), int(m.group(2))
        elif line.startswith("RRULE:"):
            rrule_line = line[6:].strip()
        elif "FREQ=" in line and not rrule_line:
            rrule_line = line

    if not rrule_line:
        return []

    params: dict[str, str] = {}
    for kv in rrule_line.split(";"):
        if "=" in kv:
            k, v = kv.split("=", 1)
            params[k.strip().upper()] = v.strip().upper()

    freq = params.get("FREQ", "DAILY")
    hrs = [int(x) for x in params.get("BYHOUR", str(dtstart_h)).split(",") if x.strip().isdigit()]
    mins = [int(x) for x in params.get("BYMINUTE", str(dtstart_m)).split(",") if x.strip().isdigit()]
    if not hrs:
        hrs = [dtstart_h]
    if not mins:
        mins = [dtstart_m]
    hrs = sorted({h for h in hrs if 0 <= h <= 23})
    mins = sorted({m for m in mins if 0 <= m <= 59})
    day_slots = [f"{h:02d}:{m:02d}" for h in hrs for m in mins]

    bydays: set[int] = set()
    if "BYDAY" in params:
        for tok in params["BYDAY"].split(","):
            tok = tok.strip()[-2:]
            if tok in _RRULE_WEEKDAY_MAP:
                bydays.add(_RRULE_WEEKDAY_MAP[tok])

    bymonthdays: set[int] = set()
    if "BYMONTHDAY" in params:
        for tok in params["BYMONTHDAY"].split(","):
            if tok.strip().isdigit():
                bymonthdays.add(int(tok.strip()))

    results: list[tuple[str, str, str]] = []
    for offset in range(days):
        d = start_day + timedelta(days=offset)
        matched = False
        if freq == "DAILY":
            matched = True
        elif freq == "WEEKLY":
            matched = (d.weekday() in bydays) if bydays else True
        elif freq == "MONTHLY":
            matched = (d.day in bymonthdays) if bymonthdays else (d.day == 1)
        elif freq == "HOURLY":
            matched = True

        if not matched:
            continue
        dkey = d.isoformat()
        if len(day_slots) > MAX_SLOTS_PER_DAY or freq == "HOURLY":
            cadence = "Hourly" if freq == "HOURLY" else f"×{len(day_slots)}/day"
            results.append((dkey, day_slots[0], cadence))
        else:
            for hhmm in day_slots:
                results.append((dkey, hhmm, ""))
    return results


def discover_dsh_schedules(
    schedule_file: Path | None = None,
    start_day: date | None = None,
    window_days: int = SYNC_WINDOW_DAYS,
) -> tuple[list[dict[str, Any]], int, bool]:
    """Read DeepSeek Harness scheduled tasks from `~/.dsh/storages/schedule.json` (read-only)."""
    sfile = Path(schedule_file) if schedule_file is not None else default_dsh_schedule_file()
    if not sfile.exists() or not sfile.is_file():
        return [], 0, False

    try:
        raw = json.loads(sfile.read_text(encoding="utf-8"))
    except Exception:
        return [], 0, True

    tasks_map = ((raw.get("tables") or {}).get("tasks") or {}) if isinstance(raw, dict) else {}
    if not isinstance(tasks_map, dict):
        return [], 0, True

    base_day = start_day or date.today()
    end_day = base_day + timedelta(days=window_days - 1)
    occurrences: list[dict[str, Any]] = []
    rule_count = 0

    for tid, entry in sorted(tasks_map.items()):
        if not isinstance(entry, dict):
            continue
        if str(entry.get("status") or "").strip().lower() != "active":
            continue
        rec = entry.get("record")
        if not isinstance(rec, dict):
            continue

        ext_id = str(rec.get("id") or tid).strip()
        title = str(rec.get("title") or ext_id).strip()
        kind = str(rec.get("kind") or "").strip().lower()

        last_deliv_str = ""
        last_deliv = entry.get("lastDelivery")
        if isinstance(last_deliv, dict) and last_deliv.get("deliveredAt"):
            dt_d = _parse_iso_to_local(str(last_deliv["deliveredAt"]))
            if dt_d is not None:
                last_deliv_str = dt_d.strftime("%Y-%m-%d %H:%M")

        slots: list[tuple[str, str, str]] = []
        if kind == "rrule" and rec.get("rrule"):
            slots = _expand_dsh_rrule(str(rec["rrule"]), base_day, window_days)
        elif rec.get("scheduledAt"):
            dt_s = _parse_iso_to_local(str(rec["scheduledAt"]))
            if dt_s is not None:
                d_s = dt_s.date()
                if base_day <= d_s <= end_day:
                    slots = [(d_s.isoformat(), dt_s.strftime("%H:%M"), "")]

        if not slots:
            continue
        rule_count += 1
        note_hint = f"DSH 定时任务 · 最近触发 {last_deliv_str}" if last_deliv_str else "DSH 定时任务"
        for dkey, hhmm, cadence in slots:
            occurrences.append({
                "date": dkey,
                "time": hhmm,
                "title": title,
                "note": note_hint,
                "sync_source": "dsh",
                "agent_name": "DSH",
                "external_id": ext_id,
                "sync_key": f"dsh:{ext_id}:{dkey}:{hhmm}",
                "cadence": cadence,
                "last_delivered_at": last_deliv_str,
            })

    return occurrences, rule_count, True


def _make_sync_task_id(sync_key: str) -> str:
    digest = hashlib.sha1(sync_key.encode("utf-8")).hexdigest()[:10]
    return f"sync-{digest}"


def sync_external_sources(
    data_file: Path = store.DEFAULT_DATA_FILE,
    ag_sidecars_dir: Path | None = None,
    dsh_schedule_file: Path | None = None,
    start_day: date | None = None,
    window_days: int = SYNC_WINDOW_DAYS,
) -> dict[str, Any]:
    """Reconcile read-only external schedules into Kairo's `schedule_data.json`."""
    base_day = start_day or date.today()
    today_key = base_day.isoformat()
    end_key = (base_day + timedelta(days=window_days - 1)).isoformat()

    # Probe availability & enabled flags safely before acquiring write lock
    current = store.read_data(data_file, create_if_missing=True)
    src_cfg = current.get("meta", {}).get("sync_sources") or {}
    ag_enabled = bool(src_cfg.get("antigravity", True))
    dsh_enabled = bool(src_cfg.get("dsh", True))

    ag_occ, ag_rules, ag_detected = discover_antigravity_schedules(
        sidecars_dir=ag_sidecars_dir, start_day=base_day, window_days=window_days
    )
    dsh_occ, dsh_rules, dsh_detected = discover_dsh_schedules(
        schedule_file=dsh_schedule_file, start_day=base_day, window_days=window_days
    )

    desired: list[dict[str, Any]] = []
    if ag_enabled:
        desired.extend(ag_occ)
    if dsh_enabled:
        desired.extend(dsh_occ)

    desired_by_key = {occ["sync_key"]: occ for occ in desired}

    def _mut(data: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        added = 0
        updated = 0
        removed = 0
        changed = False

        # Index existing synced tasks in window [today .. end_key]
        existing_by_key: dict[str, tuple[str, dict[str, Any]]] = {}
        for dkey, day_obj in list(data.get("days", {}).items()):
            if not isinstance(day_obj, dict):
                continue
            tasks = day_obj.get("tasks")
            if not isinstance(tasks, list):
                continue
            kept: list[dict[str, Any]] = []
            for t in tasks:
                ag = t.get("agent") if isinstance(t.get("agent"), dict) else {}
                s_src = str(ag.get("sync_source") or "")
                s_key = str(ag.get("sync_key") or "")
                if s_src in ("antigravity", "dsh") and s_key:
                    if today_key <= dkey <= end_key and s_key not in desired_by_key:
                        # Only prune untouched pending future items; preserve historical/reported runs!
                        if t.get("status", "pending") == "pending" and not t.get("last_run"):
                            removed += 1
                            changed = True
                            continue
                    existing_by_key[s_key] = (dkey, t)
                kept.append(t)
            if len(kept) != len(tasks):
                day_obj["tasks"] = kept

        for s_key, occ in desired_by_key.items():
            dkey = occ["date"]
            if s_key in existing_by_key:
                _, task = existing_by_key[s_key]
                ag = task.setdefault("agent", {})
                if task.get("title") != occ["title"]:
                    task["title"] = occ["title"]
                    changed = True
                    updated += 1
                if occ["note"] and task.get("note") != occ["note"] and not task.get("last_run"):
                    task["note"] = occ["note"]
                    changed = True
                    updated += 1
                if task.get("time") != occ["time"]:
                    task["time"] = occ["time"]
                    ag["scheduled_time"] = occ["time"]
                    changed = True
                    updated += 1
                if ag.get("cadence", "") != occ["cadence"]:
                    if occ["cadence"]:
                        ag["cadence"] = occ["cadence"]
                    else:
                        ag.pop("cadence", None)
                    changed = True
                    updated += 1
                if occ["last_delivered_at"] and ag.get("last_delivered_at") != occ["last_delivered_at"]:
                    ag["last_delivered_at"] = occ["last_delivered_at"]
                    changed = True
            else:
                day_obj = data["days"].setdefault(
                    dkey,
                    {"tag": "Agent", "tag_type": "accent", "title": "", "tasks": []},
                )
                ag_meta: dict[str, Any] = {
                    "agent_name": occ["agent_name"],
                    "scheduled_time": occ["time"],
                    "sync_source": occ["sync_source"],
                    "external_id": occ["external_id"],
                    "sync_key": s_key,
                }
                if occ["cadence"]:
                    ag_meta["cadence"] = occ["cadence"]
                if occ["last_delivered_at"]:
                    ag_meta["last_delivered_at"] = occ["last_delivered_at"]
                new_task = store.normalize_task({
                    "id": _make_sync_task_id(s_key),
                    "title": occ["title"],
                    "note": occ["note"],
                    "time": occ["time"],
                    "done": False,
                    "status": "pending",
                    "source": "agent",
                    "links": [],
                    "agent": ag_meta,
                })
                day_obj.setdefault("tasks", []).append(new_task)
                added += 1
                changed = True

        return changed, {"changed": changed, "added": added, "updated": updated, "removed": removed}

    _, stats = store.mutate_data(_mut, data_file=data_file)
    stats["sources"] = {
        "antigravity": {"enabled": ag_enabled, "rules": ag_rules, "detected": ag_detected},
        "dsh": {"enabled": dsh_enabled, "rules": dsh_rules, "detected": dsh_detected},
        "inbox": {"enabled": bool(src_cfg.get("inbox", True)), "dir": str(inbox_dir_for(data_file))},
    }
    return stats


def _rotate_dir(folder: Path, max_keep: int) -> None:
    try:
        files = sorted(
            [p for p in folder.iterdir() if p.is_file()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for stale in files[max_keep:]:
            try:
                stale.unlink()
            except OSError:
                pass
    except OSError:
        pass


def ingest_inbox(
    data_file: Path = store.DEFAULT_DATA_FILE,
    inbox_dirs: list[Path] | None = None,
) -> dict[str, Any]:
    """Ingest any `*.json` report files dropped into local `inbox/` (and optional global `~/.kairo/inbox/`)."""
    dirs_to_scan = [Path(d) for d in inbox_dirs] if inbox_dirs is not None else [ensure_inbox_dir(data_file)]
    # Deduplicate resolved paths
    unique_dirs: list[Path] = []
    seen_dirs: set[str] = set()
    for d in dirs_to_scan:
        try:
            d.mkdir(parents=True, exist_ok=True)
            key = str(d.resolve()).lower()
        except OSError:
            continue
        if key not in seen_dirs:
            seen_dirs.add(key)
            unique_dirs.append(d)

    ingested = 0
    errors = 0

    for idir in unique_dirs:
        try:
            candidates = sorted(
                [p for p in idir.glob("*.json") if p.is_file() and not p.name.startswith(".")],
                key=lambda p: p.stat().st_mtime,
            )
        except OSError:
            continue
        if not candidates:
            continue

        processed_dir = idir / "processed"
        error_dir = idir / "error"

        for fp in candidates:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            try:
                raw_text = fp.read_text(encoding="utf-8-sig")
                payload = json.loads(raw_text)
                items = payload if isinstance(payload, list) else [payload]
                if not items or not all(isinstance(it, dict) for it in items):
                    raise ValueError("Inbox JSON must be an object or array of objects")

                for item in items:
                    raw_ec = item.get("exit_code")
                    ec = int(raw_ec) if raw_ec is not None and str(raw_ec).strip() != "" else None
                    raw_dur = item.get("duration_ms")
                    dur = int(raw_dur) if raw_dur is not None and str(raw_dur).strip() != "" else None
                    store.report_run(
                        data_file=data_file,
                        title=str(item.get("title") or ""),
                        status=str(item.get("status") or "done"),
                        tool=str(item.get("tool") or item.get("agent") or item.get("agent_name") or ""),
                        summary=str(item.get("summary") or ""),
                        log=str(item.get("log") or ""),
                        date_str=str(item.get("date") or ""),
                        time_str=str(item.get("time") or ""),
                        task_id=str(item.get("task_id") or ""),
                        external_id=str(item.get("external_id") or ""),
                        exit_code=ec,
                        duration_ms=dur,
                        links=item.get("links") if isinstance(item.get("links"), list) else None,
                        note=str(item.get("note") or ""),
                        triggered_by=str(item.get("triggered_by") or ""),
                    )
                    ingested += 1

                processed_dir.mkdir(parents=True, exist_ok=True)
                shutil.move(str(fp), str(processed_dir / f"{stamp}_{fp.name}"))
                _rotate_dir(processed_dir, MAX_PROCESSED_FILES)
            except Exception as exc:
                errors += 1
                try:
                    error_dir.mkdir(parents=True, exist_ok=True)
                    err_target = error_dir / f"{stamp}_{fp.name}"
                    shutil.move(str(fp), str(err_target))
                    err_target.with_suffix(".err.txt").write_text(str(exc), encoding="utf-8")
                    _rotate_dir(error_dir, MAX_ERROR_FILES)
                except OSError:
                    pass

    return {"ingested": ingested, "errors": errors, "changed": ingested > 0}


def _has_inbox_json(inbox_dir: Path) -> bool:
    """Fast metadata-only check: returns True only if inbox/ has at least one *.json drop file."""
    try:
        with os.scandir(inbox_dir) as it:
            for entry in it:
                name = entry.name
                if not name.startswith(".") and name.lower().endswith(".json") and entry.is_file():
                    return True
    except OSError:
        return False
    return False


def _sources_fingerprint() -> tuple[Any, ...]:
    """Metadata-only (mtime_ns, size) fingerprint of external schedule configs. Zero file reads."""
    day_key = date.today().isoformat()

    dsh_file = default_dsh_schedule_file()
    try:
        st = dsh_file.stat()
        dsh_fp: Any = (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        dsh_fp = None

    ag_dir = default_antigravity_sidecars_dir()
    ag_items: list[tuple[str, int, int]] = []
    try:
        with os.scandir(ag_dir) as it:
            for entry in it:
                if not entry.is_dir():
                    continue
                cfg = Path(entry.path) / "sidecar.json"
                try:
                    cst = cfg.stat()
                    ag_items.append((entry.name, int(cst.st_mtime_ns), int(cst.st_size)))
                except OSError:
                    pass
    except OSError:
        pass
    ag_items.sort()
    return (day_key, dsh_fp, tuple(ag_items))


class KairoSyncWatcher:
    """Zero-idle-read daemon thread: checks Inbox metadata every 2s and external sources every 30s."""

    def __init__(
        self,
        data_file: Path = store.DEFAULT_DATA_FILE,
        on_change: Callable[[dict[str, Any]], None] | None = None,
        inbox_interval: float = 2.0,
        source_interval: float = 30.0,
    ) -> None:
        self.data_file = Path(data_file)
        self.on_change = on_change
        self.inbox_interval = max(1.0, float(inbox_interval))
        self.source_interval = max(5.0, float(source_interval))
        self._stop = threading.Event()
        self._started = False
        self._sync_lock = threading.Lock()
        self._last_sync_info: dict[str, Any] = {}
        self._last_source_fp: tuple[Any, ...] | None = None

    def _notify(self) -> None:
        if not self.on_change:
            return
        try:
            fresh = store.read_data(self.data_file, create_if_missing=False)
            self.on_change(fresh)
        except Exception:
            pass

    def _inbox_dirs(self) -> list[Path]:
        return [ensure_inbox_dir(self.data_file), global_inbox_dir()]

    def sync_now(self) -> dict[str, Any]:
        with self._sync_lock:
            self._last_source_fp = _sources_fingerprint()
            src_res = sync_external_sources(self.data_file)
            cur = store.read_data(self.data_file, create_if_missing=False)
            inbox_on = bool((cur.get("meta", {}).get("sync_sources") or {}).get("inbox", True))
            ib_res = (
                ingest_inbox(self.data_file, inbox_dirs=self._inbox_dirs())
                if inbox_on
                else {"ingested": 0, "errors": 0, "changed": False}
            )
            self._last_sync_info = {**src_res, "inbox": ib_res}
            if src_res.get("changed") or ib_res.get("changed"):
                self._notify()
            return self._last_sync_info

    def get_last_sync_info(self) -> dict[str, Any]:
        if not self._last_sync_info:
            return self.sync_now()
        return self._last_sync_info

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        watch_dirs = self._inbox_dirs()
        for d in watch_dirs:
            d.mkdir(parents=True, exist_ok=True)

        def _loop() -> None:
            # Initial sync shortly after startup
            try:
                self.sync_now()
            except Exception:
                pass

            elapsed = 0.0
            while not self._stop.wait(self.inbox_interval):
                elapsed += self.inbox_interval
                try:
                    # Fast metadata-only check: zero disk reads or locks when both inboxes are empty!
                    if any(_has_inbox_json(d) for d in watch_dirs):
                        cur = store.read_data(self.data_file, create_if_missing=False)
                        inbox_on = bool((cur.get("meta", {}).get("sync_sources") or {}).get("inbox", True))
                        if inbox_on:
                            with self._sync_lock:
                                ib_res = ingest_inbox(self.data_file, inbox_dirs=watch_dirs)
                            if ib_res.get("changed"):
                                self._notify()
                    if elapsed >= self.source_interval:
                        elapsed = 0.0
                        fp = _sources_fingerprint()
                        if fp != self._last_source_fp:
                            with self._sync_lock:
                                self._last_source_fp = fp
                                src_res = sync_external_sources(self.data_file)
                                self._last_sync_info = {**src_res, "inbox": {"ingested": 0, "errors": 0, "changed": False}}
                            if src_res.get("changed"):
                                self._notify()
                except Exception:
                    pass

        threading.Thread(target=_loop, daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
