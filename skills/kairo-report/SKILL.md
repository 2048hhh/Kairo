---
name: kairo-report
description: Report scheduled or automated task execution outcomes (done, failed, running) to the Kairo desktop calendar board without MCP. Trigger whenever a scheduled/automated task completes or fails, or when the user asks to log a task result to Kairo.
---

# Kairo Report (Zero-MCP)

Report automated task outcomes to Kairo by dropping a tiny UTF-8 JSON file into the user's global Kairo inbox:

- **Windows:** `%USERPROFILE%\.kairo\inbox\<unique-name>.json`
- **Path shortcut:** `~/.kairo/inbox/<unique-name>.json`

Create the directory if it does not exist. Kairo ingests the file within ~2 seconds, matches today's scheduled task automatically (or creates a new card), updates `✓` / `×`, and archives the drop file.

## JSON Schema

```json
{
  "title": "Exact task title (required unless external_id is set)",
  "tool": "Your agent name, e.g. DSH / Antigravity / Claude Code / Codex",
  "status": "done",
  "summary": "One-line human-readable outcome",
  "external_id": "Optional schedule ID (e.g. sidecar folder name or DSH task id)",
  "log": "Optional detailed output or error traceback",
  "links": [
    { "label": "Optional link label", "target": "https://... or local path" }
  ]
}
```

### Field Rules
- `status`: `"done"` (`✓`), `"failed"` (`×`), or `"running"` (`⟳`).
- `date` / `time`: optional (`YYYY-MM-DD` / `HH:MM`); defaults to today and current time.
- **File naming:** use a unique filename such as `kairo-20261219-180005.json` so concurrent runs never overwrite each other.

## When to Report
1. **Always report** at the end of a scheduled/recurring automation run (or when it fails).
2. **Do not report** ordinary interactive chat turns unless the user explicitly asks to log to Kairo.
3. **Never fake success:** if any required step errored or exited non-zero, set `"status": "failed"` and put the concise error reason in `"summary"`.
4. **Optional direct CLI (works even when Kairo is closed):** if `~/.kairo/runtime.json` exists, you may instead run `python "<report_cli>" --title "..." --tool "..." --status done|failed --summary "..."`.
