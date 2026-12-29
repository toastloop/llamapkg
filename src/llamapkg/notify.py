# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Linux desktop notifications (`notify-send`) and optional `systemd --user` update timer."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

from llamapkg import __app_id__, __app_name__

SERVICE_UNIT_NAME = "llamapkg-check.service"
TIMER_UNIT_NAME = "llamapkg-check.timer"


@dataclass(slots=True)
class UpdateTimerStatus:
    """Status of LlamaPkg's optional `systemd --user` background update-check timer."""

    installed: bool
    service_file: Path
    timer_file: Path
    on_calendar: str | None = None
    exec_command: str | None = None
    systemctl_available: bool = False
    systemctl_note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["service_file"] = str(self.service_file)
        data["timer_file"] = str(self.timer_file)
        return data


def send_desktop_notification(
    title: str,
    body: str,
    *,
    urgency: str = "normal",
    icon: str = __app_id__,
    platform: str | None = None,
) -> tuple[bool, str]:
    """Send a native desktop notification (Linux notify-send, macOS osascript, Windows PowerShell)."""
    plat = (platform or sys.platform).lower()

    if plat == "darwin":
        osascript = shutil.which("osascript")
        if not osascript:
            return False, "osascript not found for macOS notifications."
        esc_title = title.replace("\\", "\\\\").replace('"', '\\"')
        esc_body = body.replace("\\", "\\\\").replace('"', '\\"')
        script = f'display notification "{esc_body}" with title "{esc_title}"'
        try:
            proc = subprocess.run([osascript, "-e", script], capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"Failed running osascript: {exc}"
        if proc.returncode != 0:
            return False, f"osascript exited {proc.returncode}: {(proc.stderr or proc.stdout).strip()}"
        return True, "Sent macOS desktop notification."

    if plat.startswith("win"):
        ps = shutil.which("powershell") or shutil.which("pwsh")
        if not ps:
            return False, "PowerShell not found for Windows desktop notifications."
        ps_title = title.replace("'", "''")
        ps_body = body.replace("'", "''")
        ps_script = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$n = New-Object System.Windows.Forms.NotifyIcon; "
            "$n.Icon = [System.Drawing.SystemIcons]::Information; "
            "$n.Visible = $true; "
            f"$n.ShowBalloonTip(5000, '{ps_title}', '{ps_body}', [System.Windows.Forms.ToolTipIcon]::Info); "
            "Start-Sleep -Milliseconds 300; $n.Dispose()"
        )
        try:
            proc = subprocess.run(
                [ps, "-NoProfile", "-NonInteractive", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"Failed running Windows notification: {exc}"
        if proc.returncode != 0:
            return False, f"Windows notification exited {proc.returncode}"
        return True, "Sent Windows desktop notification."

    exe = shutil.which("notify-send")
    if not exe:
        return False, "notify-send not found (install libnotify-bin / libnotify for desktop notifications)."
    urg = urgency if urgency in {"low", "normal", "critical"} else "normal"
    cmd = [
        exe,
        f"--app-name={__app_name__}",
        f"--urgency={urg}",
        f"--icon={icon}",
        title,
        body,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Failed running notify-send: {exc}"
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        return False, f"notify-send exited {proc.returncode}: {err or 'no desktop session'}"
    return True, "Sent desktop notification."


def default_systemd_user_dir(home: Path | None = None) -> Path:
    xdg_cfg = os.environ.get("XDG_CONFIG_HOME")
    if xdg_cfg and home is None:
        return Path(xdg_cfg).expanduser() / "systemd" / "user"
    return (home or Path.home()).expanduser() / ".config" / "systemd" / "user"


def _resolve_cli_exec(exec_override: str | None = None) -> str:
    if exec_override and exec_override.strip():
        return exec_override.strip()
    cli_bin = shutil.which("llamapkg")
    if cli_bin:
        return cli_bin
    return f"{sys.executable} -m llamapkg"


def render_service_unit(*, exec_cmd: str) -> str:
    return (
        "[Unit]\n"
        f"Description={__app_name__} Sims 4 Mod Update & Patch Check\n"
        "After=network-online.target\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart={exec_cmd} update --check-only --notify\n"
    )


def render_timer_unit(*, on_calendar: str = "daily") -> str:
    cal = on_calendar.strip() or "daily"
    return (
        "[Unit]\n"
        f"Description=Periodic {__app_name__} Sims 4 Mod Update & Patch Check\n"
        "\n"
        "[Timer]\n"
        f"OnCalendar={cal}\n"
        "RandomizedDelaySec=15m\n"
        "Persistent=true\n"
        "\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )


def get_timer_status(
    *,
    systemd_dir: Path | None = None,
    home: Path | None = None,
) -> UpdateTimerStatus:
    sdir = (systemd_dir or default_systemd_user_dir(home)).expanduser()
    svc = sdir / SERVICE_UNIT_NAME
    tmr = sdir / TIMER_UNIT_NAME
    on_cal: str | None = None
    exec_cmd: str | None = None
    if tmr.is_file():
        for line in tmr.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip().startswith("OnCalendar="):
                on_cal = line.split("=", 1)[1].strip()
                break
    if svc.is_file():
        for line in svc.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip().startswith("ExecStart="):
                exec_cmd = line.split("=", 1)[1].strip()
                break
    return UpdateTimerStatus(
        installed=svc.is_file() and tmr.is_file(),
        service_file=svc,
        timer_file=tmr,
        on_calendar=on_cal,
        exec_command=exec_cmd,
        systemctl_available=bool(shutil.which("systemctl")),
    )


def install_update_timer(
    *,
    on_calendar: str = "daily",
    exec_override: str | None = None,
    systemd_dir: Path | None = None,
    home: Path | None = None,
    run_systemctl: bool = True,
) -> UpdateTimerStatus:
    """Install a `systemd --user` service + timer for periodic background update notifications."""
    sdir = (systemd_dir or default_systemd_user_dir(home)).expanduser()
    sdir.mkdir(parents=True, exist_ok=True)
    exec_cmd = _resolve_cli_exec(exec_override)
    svc = sdir / SERVICE_UNIT_NAME
    tmr = sdir / TIMER_UNIT_NAME

    svc.write_text(render_service_unit(exec_cmd=exec_cmd), encoding="utf-8")
    tmr.write_text(render_timer_unit(on_calendar=on_calendar), encoding="utf-8")

    note: str | None = None
    systemctl = shutil.which("systemctl")
    if run_systemctl and systemctl:
        try:
            subprocess.run([systemctl, "--user", "daemon-reload"], capture_output=True, timeout=10)
            proc = subprocess.run(
                [systemctl, "--user", "enable", "--now", TIMER_UNIT_NAME],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if proc.returncode == 0:
                note = f"Enabled and started {TIMER_UNIT_NAME}."
            else:
                note = (proc.stderr or proc.stdout or "").strip() or "systemctl enable skipped (no user bus)."
        except (OSError, subprocess.SubprocessError) as exc:
            note = f"systemctl skipped: {exc}"

    st = get_timer_status(systemd_dir=sdir)
    st.systemctl_note = note
    return st


def uninstall_update_timer(
    *,
    systemd_dir: Path | None = None,
    home: Path | None = None,
    run_systemctl: bool = True,
) -> UpdateTimerStatus:
    """Disable and remove LlamaPkg's `systemd --user` update-check timer."""
    sdir = (systemd_dir or default_systemd_user_dir(home)).expanduser()
    svc = sdir / SERVICE_UNIT_NAME
    tmr = sdir / TIMER_UNIT_NAME
    systemctl = shutil.which("systemctl")
    note: str | None = None
    if run_systemctl and systemctl:
        try:
            subprocess.run(
                [systemctl, "--user", "disable", "--now", TIMER_UNIT_NAME],
                capture_output=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            pass
    svc.unlink(missing_ok=True)
    tmr.unlink(missing_ok=True)
    if run_systemctl and systemctl:
        try:
            subprocess.run([systemctl, "--user", "daemon-reload"], capture_output=True, timeout=10)
            note = f"Removed and reloaded systemd user units."
        except (OSError, subprocess.SubprocessError):
            pass
    st = get_timer_status(systemd_dir=sdir)
    st.systemctl_note = note
    return st
