# FileJunction

A connection manager and dual-pane file browser for Linux and Windows — SFTP, SMB (password or NTLM
hash), FTP/FTPS, WebDAV and S3, with SSH/RDP/VNC launchers, per-file permissions, and proxy chains.

![FileJunction main window](docs/main-window.png)

![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)
![Platform: Linux | Windows](https://img.shields.io/badge/Platform-Linux%20%7C%20Windows-blue.svg)

## Features

- **One dual-pane window** — browse two places at once (your computer and a server, or two servers)
  and move files between them by drag-and-drop or a keystroke.
- **Many protocols** — SFTP, SMB, FTP/FTPS, WebDAV and S3 in the file panes; SSH, RDP and VNC open
  in your installed client.
- **Saved connections** — a sidebar grouped by favorites and tags, with fuzzy search and a Ctrl+K
  command palette. Paste an address to prefill a new connection.
- **SMB with NTLM hashes** — sign in with a password or an NTLM hash (pass-the-hash).
- **Permissions at a glance** — Permissions, Owner and Access columns for Linux and Windows servers,
  plus a live *Check my access*.
- **Proxy chains** — route a connection through SSH jump hosts and/or a SOCKS5/SOCKS4/HTTP proxy.
- **Secrets stay local** — passwords and hashes are kept under `~/.config/filejunction/` (Linux) or
  `%APPDATA%\filejunction\` (Windows), never in the connections file.

## Download

Grab the prebuilt executable for your platform from the
[latest release](https://github.com/wjacobf0/FileJunction/releases/latest). Each is a single
self-contained file — no Python needed.

**Linux** (`FileJunction-linux-x86_64`):

```sh
chmod +x FileJunction-linux-x86_64
./FileJunction-linux-x86_64
```

If it won't start with a `Could not load the Qt platform plugin "xcb"` error, install one system
library: `sudo apt install libxcb-cursor0` (Debian/Ubuntu), `sudo dnf install xcb-util-cursor`
(Fedora), or `sudo pacman -S xcb-util-cursor` (Arch).

**Windows** (`FileJunction-windows-x86_64.exe`):

Download and double-click it. The binary isn't code-signed, so Windows SmartScreen may show
"Windows protected your PC" — click **More info → Run anyway**. Windows 10/11 x64.

Verify a download against its `.sha256` file if you like.

## How to use

### 1. Add a connection

Click **＋ New connection** (or press Ctrl+N). Pick the protocol, fill in the host and sign-in
details, and press **Test connection** to check it before saving. The quickest way to start is to
paste an address into the box at the top — `sftp://me@host`, `smb://nas/share`, or `\\nas\share` —
and the fields fill in for you.

![Connection editor](docs/connection-editor.png)

Saved connections appear in the left sidebar, grouped into **Favorites** and by their first tag.
Double-click one (or select it and press Enter) to open it in the active pane. Right-click a
connection to open it in the left or right pane specifically, edit it, duplicate it, or delete it.

To connect fast without the mouse, press **Ctrl+K** for the command palette, type a few letters of
any saved connection, and hit Enter.

### 2. Browse and transfer files

The window has two panes. Either can show your computer or a server; the active pane has a
highlighted border. Double-click a folder to enter it, use the ◀ and ▲ buttons (or Backspace) to go
back and up, and type a path into the address bar to jump straight there.

To copy files or folders:

- **Drag** a selection from one pane onto the other (drop it on a folder to copy inside it), or
- select items and press **F5** to copy them to the other pane.

Transfers run in the queue at the bottom with a progress bar and a **Cancel** button, so you can
keep working while they run. Server-to-server copies work too — the data streams through
FileJunction. Right-click for New folder, Rename (F2), Delete (Del) and Show hidden files.

**Resize the columns** to give long file names more room: drag any header divider, or double-click a
divider to fit that column to its contents. Right-click → *Fit columns to contents* re-balances them
all. The Name column fills the pane by default.

### 3. See what you can read and edit

Every file list has **Permissions**, **Owner** and **Access** columns. *Access* reads "Read · Edit",
"Read only" or "No access" — on Linux servers it interprets the Unix permission bits for your
account, and on Windows/SMB shares it reflects the file attributes.

Select an item and press **Alt+Enter** (or right-click → *Properties*) for full details. The
**Check my access** button asks the server directly: for files it opens them without changing
anything; for folders it creates and deletes a tiny temporary file.

![Properties and access check](docs/properties.png)

### 4. Connect through a proxy chain

To reach a server that sits behind a bastion or a proxy, open the connection editor and use the
**Proxy chain** section. Add hops in the order the traffic should flow through them. Each hop is
either an **SSH jump host** (chain as many as you like) or a **SOCKS5 / SOCKS4 / HTTP** proxy, and
each keeps its own credentials. A SOCKS/HTTP proxy must be the first hop; SSH jump hosts follow it —
so a chain like `SOCKS5 → bastion1 → bastion2 → target` is valid.

![Add a proxy hop](docs/proxy-hop.png)

Proxy-chain support by protocol:

| Protocol | Proxy chains |
| --- | --- |
| SFTP, SSH | Full chains: a leading SOCKS/HTTP proxy and any number of SSH jump hosts |
| SMB | Full chains, tunneled through a local port-forward |
| WebDAV, S3 | A single SOCKS5/SOCKS4/HTTP proxy (no SSH jump hosts) |
| FTP/FTPS | Not supported — its separate data connections can't be tunneled reliably |

For SSH terminals the chain becomes `ssh -J` jump options (plus a `ProxyCommand` for a leading
SOCKS proxy).

### Keyboard shortcuts

| Key | Action | Key | Action |
| --- | --- | --- | --- |
| Ctrl+K | Quick connect palette | F5 | Copy selection to other pane |
| Ctrl+N | New connection | F7 | New folder |
| Ctrl+F | Search connections | F2 | Rename |
| Ctrl+L | Edit the path | Del | Delete |
| Ctrl+R | Refresh | Alt+Enter | Properties / permissions |
| Ctrl+H | Toggle hidden files | Tab | Switch panes |

## Where your data is stored

Connection metadata lives in `connections.json` and secrets (passwords, NTLM hashes, key
passphrases and per-hop secrets) in a separate `secrets.json`, under
`~/.config/filejunction/` on Linux and `%APPDATA%\filejunction\` on Windows. Secrets are plain
text (file mode `0600` on Linux). Neither file is ever written to the project or a release.

## Run from source

Works on Linux and Windows (Python 3.10+):

```sh
pip install -e .
filejunction            # or: python -m filejunction
```

## Build your own executable

This produces a binary matching your exact system, the surest way to avoid library mismatches. Run
it on the OS you want to target — PyInstaller builds for the platform it runs on:

```sh
pip install -e . pyinstaller
pyinstaller --clean --noconfirm FileJunction.spec
# Linux:   ./dist/FileJunction
# Windows: dist\FileJunction.exe
```

## Platform notes

Everything works on both Linux and Windows. A few things differ:

- **Permissions columns** — Linux shows the Unix mode, owner and group; on Windows (and Windows SMB
  shares) the owner/group columns are blank and *Access* comes from the file attributes. *Check my
  access* works on both.
- **Launchers** — SSH opens in your terminal (Windows Terminal or a console on Windows; the system
  terminal on Linux). RDP uses `mstsc` on Windows and FreeRDP/Remmina on Linux. VNC needs an
  installed viewer on either (TigerVNC/TightVNC/UltraVNC on Windows).

## Develop

```sh
pip install pytest pyftpdlib wsgidav cheroot "moto[server]" PySocks
pytest                   # 48 tests, each against a real in-process server
```

The test suite's in-process servers are Unix-oriented, so the full suite runs on Linux; the Windows
build job just compiles the executable.

## Releases

Pushing a `v*` tag runs `.github/workflows/release.yml`, which builds self-contained executables for
**Linux and Windows** and attaches both to a GitHub Release:

```sh
git tag v0.2.0 && git push origin v0.2.0
```

## License

Released under the [MIT License](LICENSE) — free to use, modify and distribute.
