<div align="center">
  <img src="kairo_icon.png" width="108" alt="Kairo icon" />
  <h1>Kairo</h1>
  <p><b>A minimalist Windows 11 floating glass calendar &amp; quick-link Dynamic Island.</b></p>
  <p>极简 Windows 11 悬浮玻璃日历与本地/网页快捷启动岛 · Built with <b>Vibe Coding</b></p>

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

- **Dynamic Island Experience** — Stays as a compact top-edge pill (`336×40`) when idle so it stays out of your way; clicks open into a full calendar & task panel and auto-collapses when unfocused (with a pin lock toggle `📌`).
- **True Smooth Glass & Native Win11 Corners** — Uses Windows 11 hardware-anti-aliased rounded corners (`DWMWA_WINDOW_CORNER_PREFERENCE`) and per-pixel DWM transparency. Adjust glass color freely and slide opacity smoothly from `0%` (crystal-clear desktop behind floating text) to `100%` (solid color), plus an optional Win11 Acrylic frost toggle.
- **One-Click Web & Local Launchers** — Attach web URLs (`https://...`) and local files or folders (via native Windows file/folder dialogs) directly to any daily task and open them in one click.
- **Fast Mouse-Wheel Navigation & Postpone** — Scroll horizontally across the all-events overview strip, scroll day-by-day on both week and month calendar views, scroll vertically through daily tasks, and postpone any task (`+1d / +2d / +7d` or arbitrary date picker) while keeping all attached links intact.
- **Long-Term Goals & Flexible Recurrence** — Dedicated collapsible Long-Term Tasks section supporting date ranges (e.g. `2026.2.6–2026.6.12`), weekly weekday recurrence (e.g. Mon/Wed/Sun), and an inline multi-select month calendar for arbitrary dates. Matched dates automatically highlight on the calendar and appear in daily views with independent per-day checkoffs.
- **Browser-Like Free Resizing & Desktop Clamping** — Drag any of the 4 edges or 4 corners of the expanded panel to resize width and height (`340×380` minimum up to the desktop work area) with persistent size memory. Movement and expansion stay strictly clamped inside the desktop working area.
- **System Tray & Single-Instance Lock** — Hidden from the Windows taskbar (`WS_EX_TOOLWINDOW`), living quietly in the system tray ("Show hidden icons") with a quick context menu and a Windows named Mutex (`CreateMutexW`) that prevents duplicate instances and wakes the running window on re-launch.
- **Dedicated Full-Page Settings View** — Switches into a clean GitHub-style Settings page (responsive top tabs or left sidebar navigation on wider windows) covering Appearance, **5 languages** (`简体中文`, `繁體中文`, `English`, `日本語`, `한국어`, synced with the system tray menu), Launch at Startup (`HKCU\...\Run`), Always-on-Top toggle, configurable window-close behavior with first-close prompt, and Local Data access.

---

## Measured Resource Footprint · 实测资源占用

Measured on Windows 11 (64-bit, Edge WebView2 Runtime) while collapsed in idle state:

| Metric | Measured Value | Notes |
| :--- | :--- | :--- |
| **Idle CPU** | `~0.0%` | Event-driven; zero active polling loop when idle |
| **Idle Working Set (Task Manager)** | `~34 MB` | Trims cold pages via Win32 `EmptyWorkingSet` when collapsed |
| **Private Commit Memory** | `~155 MB` | Python + Edge WebView2 low-memory profile (GPU/WebGL/extensions disabled) |

*Transparency note:* Because the UI runs on `pywebview` (Microsoft Edge WebView2) rather than a pure C++/Win32 UI, Chromium sub-processes still hold ~155 MB of committed virtual/private memory even when idle working set is trimmed.

---

## Requirements · 运行环境

- **OS:** Windows 11 (relies on Win11 DWM APIs and pre-installed Microsoft Edge WebView2 Runtime; macOS and Linux are **not** supported)
- **Python:** Python `3.10+`
- **Dependency:** `pywebview>=5.0`

---

## Quick Start · 快速开始

```bash
git clone https://github.com/2048hhh/Kairo.git
cd Kairo
pip install -r requirements.txt
```

Run directly with Python:

```bash
python app.py
```

Or double-click `launch_kairo.vbs` to launch silently with no console window.

---

## Data & Privacy · 数据与隐私

- All schedules, links, and preferences are stored **locally** in `schedule_data.json` in the application folder (excluded via `.gitignore`).
- Zero telemetry, zero analytics, zero cloud sync, and no external network requests made by the app itself (web links only open in your default browser when you click them).

---

## Project Structure · 目录结构

```text
Kairo/
├── app.py               # Native Win11 DWM transparency, tray icon, drag/resize clamp, startup & mutex
├── ui.html              # Self-contained offline UI, 5-language i18n, calendar & settings drawer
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
