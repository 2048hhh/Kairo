<div align="center">
  <img src="kairo_icon.png" width="108" alt="Kairo icon" />
  <h1>Kairo</h1>
  <p><b>A minimalist Windows 11 floating glass calendar, quick-link launcher &amp; zero-MCP automation report board.</b></p>
  <p>极简 Windows 11 悬浮玻璃日历、快捷启动岛与零 MCP 自动化战报板 · Built with <b>Vibe Coding</b></p>

  <p>
    <img src="https://img.shields.io/badge/Platform-Windows_11-111111?style=for-the-badge" alt="Windows 11" />
    <img src="https://img.shields.io/badge/Python-3.10+-111111?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+" />
    <img src="https://img.shields.io/badge/Built_With-Vibe_Coding-111111?style=for-the-badge" alt="Vibe Coding" />
    <img src="https://img.shields.io/badge/License-MIT-111111?style=for-the-badge" alt="MIT License" />
  </p>
</div>

---

> **Note on Development / 关于开发方式**
>
> Kairo is a **Vibe Coding** project: product design, interaction details, edge-case testing, and iterative refinements were human-directed, while implementation was co-written with an AI coding assistant. All listed features and measured resource numbers below reflect the actual working code in this repository.

---

## Features · 功能特性

- **Dynamic Island Experience** — Stays as a compact top-edge pill (`336×40`) when idle; clicks open into a full calendar & task panel and auto-collapses when unfocused (with a pin lock toggle `📌`). Shows the next timed task (e.g. `23:10 ...`) and surfaces running/failed status dots directly on the collapsed pill.
- **True Smooth Glass & Native Win11 Corners** — Uses Windows 11 hardware-anti-aliased rounded corners (`DWMWA_WINDOW_CORNER_PREFERENCE`) and per-pixel DWM transparency. Adjust glass color freely and slide opacity smoothly from `0%` (crystal-clear desktop behind floating text) to `100%` (solid color), plus an optional Win11 Acrylic frost toggle.
- **Exact `HH:MM` Time, Editing & Advance/Postpone Scheduler** — Every daily task supports optional exact `HH:MM` time (auto-sorted chronologically ahead of all-day tasks), full inline editing, and a unified **Advance / Postpone** panel supporting `±N hr M min` (auto-rolls across midnight), `±N days`, and an interactive month calendar picker.
- **One-Click Web & Local Launchers** — Attach web URLs (`https://...`) and local files or folders (via native Windows file/folder dialogs) directly to any task and open them in one click.
- **Unified Task Statuses (`✓ / × / ○ / Running`), Filter Bar & Run Logs** — Left-click toggles `pending ↔ done (✓)`; right-click or click `× Fail` marks any task failed (`×`); past-due pending tasks automatically turn into a yellow overdue circle (`○`) on both the card and collapsed pill. Filter daily tasks by `All / Personal / Agent / Overdue / Failed`, preview one-line run summaries directly on each card, and expand terminal-style log drawers or open full `.log` files in one click.
- **Zero-MCP Automation Sync & Report Board** — Instead of reinventing a command runner or fighting per-client MCP configs, let each AI Agent keep running its own native automations while Kairo acts as your unified desktop board:
  - **Read-only local schedule sync (`kairo_sync.py`)**: Auto-discovers active scheduled automations from **Antigravity** (`~/.gemini/config/sidecars/*/sidecar.json`) and **DeepSeek Harness** (`~/.dsh/storages/schedule.json`), plotting upcoming runs onto your calendar automatically (metadata-cached idle watcher, toggles in Settings → Sync & Reports).
  - **Universal `kairo-report` Skill (`skills/kairo-report/SKILL.md`)**: Install once into DSH, Antigravity, Claude Code, Codex, or Cursor so any scheduled task knows to drop a tiny JSON report into `~/.kairo/inbox/` — zero hardcoded paths, works regardless of where Kairo is placed.
  - **Drop-in Report Inbox (`~/.kairo/inbox/*.json` & `inbox/*.json`) + One-Line CLI (`kairo_report.py`)**: Any Agent automation or shell script can drop a tiny JSON file or run one CLI command to mark a task `✓` / `×` with a summary and log — zero MCP setup, zero HTTP ports, zero context-window bloat.
- **Long-Term Goals & Flexible Recurrence** — Collapsible Long-Term Tasks section supporting date ranges, weekly weekday recurrence, and an inline multi-select month calendar with independent per-day checkoffs.
- **Browser-Like Free Resizing, System Tray & Single-Instance Lock** — 8-edge/corner resizing clamped inside the desktop working area, hidden from the taskbar (`WS_EX_TOOLWINDOW`), localized system tray menu, Windows Mutex (`CreateMutexW`), and a GitHub-style full-page Settings view in **5 languages** (`简体中文`, `繁體中文`, `English`, `日本語`, `한국어`).

---

## Zero-MCP Report Examples · 零 MCP 汇报示例

**Option 1 — Install the bundled universal Skill once (`skills/kairo-report/SKILL.md`)**

Copy `skills/kairo-report/` into your Agent's skills directory (DSH, Antigravity, Claude Code, Codex, Cursor). Whenever a scheduled automation finishes or fails, the Agent drops a tiny JSON report into `~/.kairo/inbox/` automatically (no hardcoded paths needed).

**Option 2 — Drop a JSON file into `~/.kairo/inbox/` (or `<kairo>/inbox/`)** (picked up automatically within ~2 seconds):

```json
{
  "title": "Daily Auto Backup",
  "tool": "Antigravity",
  "status": "done",
  "summary": "Backed up 42 conversations (18.4 MB)"
}
```

**Option 3 — Run one CLI command** (works even when Kairo is closed):

```bash
python kairo_report.py --title "Daily Auto Backup" --tool Antigravity --status done --summary "Backed up 42 conversations"
```

You can also copy a ready-to-paste Agent prompt template directly from **Settings → 🔄 Sync & Reports**.

---

## Measured Resource Footprint · 实测资源占用

Measured on Windows 11 (64-bit, Edge WebView2 Runtime) while collapsed in idle state:

| Metric | Measured Value | Notes |
| :--- | :--- | :--- |
| **Idle CPU** | `~0.0%` | Lightweight 1s file `stat` check, 2s inbox check & 30s read-only source sync |
| **Idle Working Set (Task Manager)** | `~16–34 MB` | Trims cold pages via Win32 `EmptyWorkingSet` when collapsed |
| **Private Commit Memory** | `~152–155 MB` | Python + Edge WebView2 low-memory profile (GPU/WebGL/extensions disabled) |

*Transparency note:* Because the UI runs on `pywebview` (Microsoft Edge WebView2) rather than a pure C++/Win32 UI, Chromium sub-processes still hold ~152 MB of committed virtual/private memory even when idle working set is trimmed.

---

## Requirements · 运行环境

- **OS:** Windows 11 (relies on Win11 DWM APIs and pre-installed Microsoft Edge WebView2 Runtime; macOS and Linux are **not** supported)
- **Python:** Python `3.10+`
- **Dependency:** `pywebview>=5.0`

---

## Quick Start · 快速开始（支持直接交给 AI Agent 一键安装）

### Option A — Hand this GitHub link to your AI Agent · 直接丢给 Agent 安装

Paste `https://github.com/2048hhh/Kairo` into **DeepSeek Harness (DSH)**, **Antigravity**, **Claude Code**, **Codex**, or **Cursor** and tell it to install Kairo. The Agent can set up everything in one command:

```bash
git clone https://github.com/2048hhh/Kairo.git
cd Kairo
python install.py --launch
```

What `python install.py` automatically does:
1. Installs `pywebview` from `requirements.txt` if missing.
2. Initializes the global zero-MCP report inbox (`~/.kairo/inbox/`) and path pointer (`~/.kairo/runtime.json`).
3. Detects installed local Agents (`~/.dsh`, `~/.gemini/config`, `~/.claude`, `~/.codex`, `~/.cursor`) and installs the bundled `skills/kairo-report/SKILL.md` into them automatically (never creates directories for Agents you don't have).
4. With `--launch`, starts Kairo silently in the background via `launch_kairo.vbs` and begins syncing Antigravity / DSH schedules onto your calendar.

*(To skip Skill installation: `python install.py --skip-skill`. To cleanly uninstall the Skill later: `python install.py --uninstall-skill`.)*

### Option B — Manual Launch · 手动启动

```bash
python app.py
```

Or double-click `launch_kairo.vbs` to launch silently with no console window. You can also manage Skill installation anytime from **Settings → 🔄 Sync & Reports**.

---

## Data & Privacy · 数据与隐私

- All schedules, links, preferences, inbox drops, and execution logs are stored **locally** in `schedule_data.json`, `inbox/`, and `logs/` (all excluded via `.gitignore`).
- External schedule sync is strictly **read-only** and never modifies external tool configs.
- Zero telemetry, zero analytics, zero cloud sync, and **zero open network/HTTP ports**.

---

## Project Structure · 目录结构

```text
Kairo/
├── app.py               # Win11 DWM transparency, tray, drag/resize clamp, hot-sync watcher & JS bridge
├── kairo_store.py       # Cross-process file-locked (msvcrt) atomic JSON store, report upsert & log rotation
├── kairo_sync.py        # Read-only external schedule sync (Antigravity / DSH) & drop-in inbox ingestion
├── kairo_report.py      # Zero-MCP one-line CLI for reporting Agent/script execution outcomes
├── install.py           # One-command installer (deps + ~/.kairo/inbox + auto-install Skill for local Agents)
├── skills/
│   └── kairo-report/
│       └── SKILL.md     # Minimalist universal Skill (DSH / Antigravity / Claude Code / Codex / Cursor)
├── ui.html              # Self-contained offline UI, 5-language i18n, calendar, filter bar & settings
├── default_schedule.py  # First-run onboarding sample schedule
├── launch_kairo.vbs     # Silent Windows launcher (no console window)
├── kairo.ico            # Multi-size Windows icon (16px–256px)
├── kairo_icon.png       # 512×512 transparent squircle icon
├── requirements.txt     # Python dependencies (pywebview)
├── LICENSE              # MIT License
└── README.md
```

---

## License

Released under the [MIT License](LICENSE).
