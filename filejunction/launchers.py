"""Protocols that aren't file browsers (SSH terminal, RDP, VNC) hand off to the best installed tool.
Works on Linux and Windows; the right client and terminal are chosen per platform."""
from __future__ import annotations

import os
import shutil
import subprocess

from .models import Auth, Connection, Protocol

_IS_WIN = os.name == "nt"

# Unix terminal emulators, in order of preference, with the flag that runs a command.
TERMINALS = [
    ("kitty", ["kitty"]), ("alacritty", ["alacritty", "-e"]), ("gnome-terminal", ["gnome-terminal", "--"]),
    ("konsole", ["konsole", "-e"]), ("xfce4-terminal", ["xfce4-terminal", "-x"]),
    ("x-terminal-emulator", ["x-terminal-emulator", "-e"]), ("xterm", ["xterm", "-e"]),
]


class LaunchError(Exception):
    pass


def _jump_spec(conn: Connection) -> tuple[list[str], list[str]]:
    """Translate the proxy chain into ssh options: SSH hops become -J jumps, a leading SOCKS/HTTP
    proxy becomes a ProxyCommand. OpenSSH handles -J on both platforms; the proxy relay uses
    netcat (nc) on Unix and ncat (from Nmap) on Windows."""
    jumps, pre = [], []
    for h in conn.hops:
        if h.hop_type.is_ssh:
            who = f"{h.username}@" if h.username else ""
            jumps.append(f"{who}{h.host}:{h.effective_port}")
        elif _IS_WIN:
            ptype = {"socks5": "socks5", "socks4": "socks4", "http": "http"}[h.type]
            pre = ["-o", f"ProxyCommand=ncat --proxy {h.host}:{h.effective_port} --proxy-type {ptype} %h %p"]
        else:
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


def _wrap_terminal(inner: list[str]) -> list[str]:
    """Wrap a command so it opens in a new terminal window."""
    if _IS_WIN:
        if shutil.which("wt"):                       # Windows Terminal, if installed
            return ["wt", *inner]
        return ["cmd", "/c", "start", "", *inner]    # fall back to a new console window
    for exe, prefix in TERMINALS:
        if shutil.which(exe):
            return prefix + inner
    raise LaunchError("No terminal emulator found.")


def rdp_command(conn: Connection) -> list[str]:
    if _IS_WIN:
        # Built-in Remote Desktop client. It prompts for the password; passing it on the command
        # line isn't supported (and wouldn't be safe).
        cmd = ["mstsc", f"/v:{conn.host}:{conn.effective_port}"]
        return cmd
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
    if _IS_WIN:
        for exe in ("vncviewer", "tvnviewer", "uvncviewer"):      # TigerVNC / TightVNC / UltraVNC
            p = shutil.which(exe)
            if p:
                return [p, f"{conn.host}::{conn.effective_port}" if exe == "vncviewer"
                        else f"{conn.host}:{conn.effective_port}"]
        raise LaunchError("No VNC viewer found. Install TigerVNC, TightVNC or UltraVNC.")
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
        return _wrap_terminal(ssh_command(conn))
    if p == Protocol.RDP:
        return rdp_command(conn)
    if p == Protocol.VNC:
        return vnc_command(conn)
    raise LaunchError(f"{p.label} cannot be launched externally.")


def launch(conn: Connection) -> list[str]:
    cmd = build_command(conn)
    if _IS_WIN:
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen(cmd, creationflags=flags, close_fds=True)
    else:
        subprocess.Popen(cmd, start_new_session=True)
    return cmd
