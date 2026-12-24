"""Protocols that aren't file browsers (SSH terminal, RDP, VNC) hand off to the best installed tool."""
from __future__ import annotations

import os
import shutil
import subprocess

from .models import Auth, Connection, Protocol

TERMINALS = [
    ("kitty", ["kitty"]), ("alacritty", ["alacritty", "-e"]), ("gnome-terminal", ["gnome-terminal", "--"]),
    ("konsole", ["konsole", "-e"]), ("xfce4-terminal", ["xfce4-terminal", "-x"]),
    ("x-terminal-emulator", ["x-terminal-emulator", "-e"]), ("xterm", ["xterm", "-e"]),
]


class LaunchError(Exception):
    pass


def _jump_spec(conn: Connection) -> tuple[list[str], list[str]]:
    """Translate the proxy chain into ssh options: SSH hops become -J jumps, a leading SOCKS/HTTP
    proxy becomes a ProxyCommand on the first SSH hop (or on the target if there are no SSH hops)."""
    jumps, pre = [], []
    for h in conn.hops:
        if h.hop_type.is_ssh:
            who = f"{h.username}@" if h.username else ""
            jumps.append(f"{who}{h.host}:{h.effective_port}")
        else:
            # ssh reaches the proxy with netcat's SOCKS/HTTP support (-x for SOCKS, -X for proxy kind).
            kind = {"socks5": "5", "socks4": "4", "http": "connect"}[h.type]
            pre = ["-o", f"ProxyCommand=nc -X {kind} -x {h.host}:{h.effective_port} %h %p"]
    opts = []
    if jumps:
        opts += ["-J", ",".join(jumps)]
    return opts, pre


def ssh_command(conn: Connection) -> list[str]:
    jumps, pre = _jump_spec(conn)
    cmd = ["ssh", "-p", str(conn.effective_port)] + jumps + pre
    if Auth(conn.auth) == Auth.KEY and conn.key_file:
        cmd += ["-i", os.path.expanduser(conn.key_file)]
    cmd.append(f"{conn.username}@{conn.host}" if conn.username else conn.host)
    return cmd


def rdp_command(conn: Connection) -> list[str]:
    for exe in ("xfreerdp3", "xfreerdp", "wlfreerdp"):
        if shutil.which(exe):
            cmd = [exe, f"/v:{conn.host}:{conn.effective_port}", "/dynamic-resolution", "+clipboard"]
            if conn.username:
                cmd.append(f"/u:{conn.username}")
            if conn.domain:
                cmd.append(f"/d:{conn.domain}")
            return cmd      # password is deliberately not on the command line (visible in `ps`); FreeRDP prompts
    if shutil.which("remmina"):
        return ["remmina", "-c", f"rdp://{conn.username + '@' if conn.username else ''}{conn.host}:{conn.effective_port}"]
    raise LaunchError("No RDP client found. Install FreeRDP (xfreerdp) or Remmina.")


def vnc_command(conn: Connection) -> list[str]:
    target = f"{conn.host}::{conn.effective_port}"
    for exe in ("vncviewer", "tigervnc", "xtigervncviewer"):
        if shutil.which(exe):
            return [exe, target]
    if shutil.which("remmina"):
        return ["remmina", "-c", f"vnc://{conn.host}:{conn.effective_port}"]
    raise LaunchError("No VNC viewer found. Install TigerVNC (vncviewer) or Remmina.")


def build_command(conn: Connection) -> list[str]:
    p = conn.proto
    if p == Protocol.SSH:
        inner = ssh_command(conn)
        for exe, prefix in TERMINALS:
            if shutil.which(exe):
                return prefix + inner
        raise LaunchError("No terminal emulator found.")
    if p == Protocol.RDP:
        cmd = rdp_command(conn)
        return cmd
    if p == Protocol.VNC:
        return vnc_command(conn)
    raise LaunchError(f"{p.label} cannot be launched externally.")


def launch(conn: Connection) -> list[str]:
    cmd = build_command(conn)
    subprocess.Popen(cmd, start_new_session=True)
    return cmd
