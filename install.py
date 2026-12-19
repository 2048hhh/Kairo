"""Kairo One-Command Installer (Agent & Human Friendly, Zero-MCP).

Designed so anyone — or any AI Agent handed the GitHub URL — can install Kairo,
its Python dependency, the global `~/.kairo/inbox/` bridge, and the bundled
`kairo-report` Skill for detected local Agents in a single command:

    python install.py

Options:
    --skip-deps        Skip `pip install -r requirements.txt`
    --skip-skill       Do not install `kairo-report` into detected Agent directories
    --uninstall-skill  Remove `kairo-report` from all detected Agent directories
    --launch           Launch Kairo silently after installation (Windows)
    --json             Output machine-readable JSON summary
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

import kairo_store as store
import kairo_sync

APP_DIR = Path(__file__).resolve().parent
SKILL_SRC = APP_DIR / "skills" / "kairo-report" / "SKILL.md"
REQUIREMENTS_FILE = APP_DIR / "requirements.txt"


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def detect_agent_skill_targets(home_dir: Path | None = None) -> list[dict[str, Any]]:
    """Inspect known local Agent config roots (read-only) without creating nonexistent roots."""
    home = Path(home_dir) if home_dir is not None else Path.home()
    specs = [
        ("antigravity", "Antigravity", home / ".gemini" / "config", home / ".gemini" / "config" / "skills" / "kairo-report" / "SKILL.md"),
        ("dsh", "DeepSeek Harness", home / ".dsh", home / ".dsh" / "skills" / "kairo-report" / "SKILL.md"),
        ("claude", "Claude Code", home / ".claude", home / ".claude" / "skills" / "kairo-report" / "SKILL.md"),
        ("codex", "Codex", home / ".codex", home / ".codex" / "skills" / "kairo-report" / "SKILL.md"),
        ("cursor", "Cursor", home / ".cursor", home / ".cursor" / "skills" / "kairo-report" / "SKILL.md"),
    ]
    results: list[dict[str, Any]] = []
    for key, label, root_dir, skill_file in specs:
        detected = root_dir.exists() and root_dir.is_dir()
        installed = skill_file.exists() and skill_file.is_file()
        results.append({
            "id": key,
            "label": label,
            "detected": detected,
            "installed": installed,
            "skill_path": str(skill_file),
        })
    return results


def install_kairo_skill(
    skill_src: Path = SKILL_SRC,
    home_dir: Path | None = None,
) -> dict[str, Any]:
    """Install bundled `kairo-report/SKILL.md` into every detected local Agent skills dir."""
    src = Path(skill_src)
    if not src.exists():
        return {"ok": False, "error": f"Skill source not found: {src}", "installed_to": [], "targets": []}

    targets = detect_agent_skill_targets(home_dir=home_dir)
    installed_to: list[str] = []
    errors: list[str] = []

    for item in targets:
        if not item["detected"]:
            continue
        dst = Path(item["skill_path"])
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            item["installed"] = True
            installed_to.append(item["label"])
        except OSError as exc:
            errors.append(f"{item['label']}: {exc}")

    return {
        "ok": len(errors) == 0,
        "installed_to": installed_to,
        "errors": errors,
        "targets": targets,
    }


def uninstall_kairo_skill(home_dir: Path | None = None) -> dict[str, Any]:
    """Remove `kairo-report` Skill from all local Agent skill directories where installed."""
    targets = detect_agent_skill_targets(home_dir=home_dir)
    removed_from: list[str] = []
    errors: list[str] = []

    for item in targets:
        dst = Path(item["skill_path"])
        if not dst.exists():
            continue
        try:
            dst.unlink()
            # Clean empty kairo-report directory if nothing else inside
            try:
                if dst.parent.name == "kairo-report" and not any(dst.parent.iterdir()):
                    dst.parent.rmdir()
            except OSError:
                pass
            item["installed"] = False
            removed_from.append(item["label"])
        except OSError as exc:
            errors.append(f"{item['label']}: {exc}")

    return {
        "ok": len(errors) == 0,
        "removed_from": removed_from,
        "errors": errors,
        "targets": targets,
    }


def _install_dependencies() -> tuple[bool, str]:
    try:
        import webview  # noqa: F401
        return True, "pywebview already installed"
    except Exception:
        pass
    if not REQUIREMENTS_FILE.exists():
        return True, "no requirements.txt"
    r = subprocess.run(
        [sys.executable, "-m", "pip", "install", "-r", str(REQUIREMENTS_FILE)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if r.returncode == 0:
        return True, "installed dependencies from requirements.txt"
    return False, (r.stderr or r.stdout or "pip install failed").strip()[:400]


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    p = argparse.ArgumentParser(
        prog="install.py",
        description="One-command Kairo setup: dependencies, global ~/.kairo/inbox, and kairo-report Skill.",
    )
    p.add_argument("--skip-deps", action="store_true", help="Skip installing Python dependencies")
    p.add_argument("--skip-skill", action="store_true", help="Skip installing kairo-report Skill")
    p.add_argument("--uninstall-skill", action="store_true", help="Uninstall kairo-report Skill from detected Agents")
    p.add_argument("--launch", action="store_true", help="Launch Kairo silently after setup")
    p.add_argument("--json", action="store_true", help="Print JSON summary")
    args = p.parse_args(argv)

    if args.uninstall_skill:
        res = uninstall_kairo_skill()
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            removed = ", ".join(res["removed_from"]) or "none"
            print(f"[Kairo] Uninstalled kairo-report Skill from: {removed}")
        return 0 if res["ok"] else 1

    dep_ok, dep_msg = (True, "skipped") if args.skip_deps else _install_dependencies()

    py_exe = Path(sys.executable)
    console_py = py_exe.with_name("python.exe")
    py_cmd = str(console_py if console_py.exists() else py_exe)
    ptr_path = kairo_sync.write_runtime_pointer(
        data_file=store.DEFAULT_DATA_FILE,
        app_dir=APP_DIR,
        python_exe=py_cmd,
    )

    skill_res = (
        {"ok": True, "installed_to": [], "errors": [], "targets": detect_agent_skill_targets()}
        if args.skip_skill
        else install_kairo_skill()
    )

    launched = False
    if args.launch and os.name == "nt":
        vbs = APP_DIR / "launch_kairo.vbs"
        if vbs.exists():
            try:
                subprocess.Popen(["wscript.exe", str(vbs)], cwd=str(APP_DIR))
                launched = True
            except OSError:
                pass

    summary = {
        "ok": dep_ok and skill_res["ok"],
        "dependencies": {"ok": dep_ok, "message": dep_msg},
        "runtime_pointer": str(ptr_path),
        "global_inbox": str(kairo_sync.global_inbox_dir()),
        "skill": skill_res,
        "launched": launched,
    }

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(f"[Kairo] Dependencies: {dep_msg}")
        print(f"[Kairo] Global inbox ready: {kairo_sync.global_inbox_dir()}")
        inst = ", ".join(skill_res.get("installed_to") or []) or "no supported local Agent detected"
        print(f"[Kairo] kairo-report Skill installed to: {inst}")
        if launched:
            print("[Kairo] Launched in background via launch_kairo.vbs")
        else:
            print(f"[Kairo] Next step: run `python app.py` or double-click `launch_kairo.vbs`")

    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
