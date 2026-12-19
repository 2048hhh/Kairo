"""Kairo Zero-MCP One-Line Report CLI.

Report any Agent or script execution result straight into Kairo's desktop calendar
board without MCP servers, HTTP ports, or background daemons.

Examples:
    python kairo_report.py --title "每日自动备份" --tool Antigravity --status done --summary "备份完成，共 42 条会话"
    python kairo_report.py --external-id ag-daily-backup --status failed --summary "磁盘空间不足" --exit-code 1
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import kairo_store as store


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _parse_links(raw_links: list[str] | None) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for item in (raw_links or []):
        if "|" in item:
            label, target = item.split("|", 1)
            label, target = label.strip(), target.strip()
        else:
            target = item.strip()
            label = target
        if not target:
            continue
        ltype = "url" if target.lower().startswith(("http://", "https://")) else "file"
        out.append({"type": ltype, "label": label or target, "target": target})
    return out


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="kairo_report",
        description="Report an Agent or script execution result into Kairo (Zero-MCP).",
    )
    p.add_argument("--data", default=None, help="Path to Kairo schedule_data.json (optional)")
    p.add_argument("--title", default="", help="Task title to match or create")
    p.add_argument("--task-id", default="", help="Exact Kairo task ID (optional)")
    p.add_argument("--external-id", default="", help="External automation ID (e.g. ag-daily-backup)")
    p.add_argument("--tool", default="", help="Source tool/agent name (e.g. Antigravity, DSH, Script)")
    p.add_argument("--status", default="done", choices=store.VALID_STATUSES, help="Execution status")
    p.add_argument("--summary", default="", help="One-line execution summary")
    p.add_argument("--note", default="", help="Optional task note when creating a new card")
    p.add_argument("--log", default="", help="Inline log text")
    p.add_argument("--log-file", default="", help="Read full log text from a file")
    p.add_argument("--date", default="", help="Target date YYYY-MM-DD (defaults to today)")
    p.add_argument("--time", default="", help="Time HH:MM (defaults to matched task or now)")
    p.add_argument("--exit-code", type=int, default=None, help="Process exit code")
    p.add_argument("--duration-ms", type=int, default=None, help="Execution duration in milliseconds")
    p.add_argument("--link", action="append", default=[], help="Attach link as 'Label|URL_or_Path' (repeatable)")
    p.add_argument("--json", action="store_true", help="Print JSON output")
    return p


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = build_parser().parse_args(argv)
    data_file = Path(args.data).expanduser() if args.data else store.DEFAULT_DATA_FILE

    log_text = args.log or ""
    if args.log_file:
        lp = Path(args.log_file).expanduser()
        if lp.exists():
            log_text = lp.read_text(encoding="utf-8", errors="replace")

    try:
        res = store.report_run(
            data_file=data_file,
            title=args.title,
            status=args.status,
            tool=args.tool,
            summary=args.summary,
            log=log_text,
            date_str=args.date,
            time_str=args.time,
            task_id=args.task_id,
            external_id=args.external_id,
            exit_code=args.exit_code,
            duration_ms=args.duration_ms,
            links=_parse_links(args.link),
            note=args.note,
        )
    except Exception as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"[Kairo] Report failed: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps({"ok": True, **res}, ensure_ascii=False, indent=2))
    else:
        t = res["task"]
        action = "created" if res.get("created") else "updated"
        print(f"[Kairo] {action} {res['date']} {t.get('time', '')} [{t['status']}] {t['title']} ({t['id']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
