# FileJunction

Connection manager and dual-pane file browser for Linux: SFTP, SMB (password or NTLM hash), FTP/FTPS, WebDAV, S3, plus SSH/RDP/VNC launchers.

## Download

Grab the prebuilt executable from the [latest release](https://github.com/wjacobf0/FileJunction/releases/latest):

```sh
chmod +x FileJunction-x86_64
./FileJunction-x86_64
```

It's a single self-contained file for Linux x86_64 — no Python needed. If it won't start with a
`Could not load the Qt platform plugin "xcb"` error, install one system library:

```sh
sudo apt install libxcb-cursor0        # Debian/Ubuntu
sudo dnf install xcb-util-cursor       # Fedora
sudo pacman -S xcb-util-cursor         # Arch
```

## Run from source

```sh
pip install -e .
filejunction            # or: python -m filejunction
```

## Build your own executable

This produces a binary matching your exact system, which is the surest way to avoid library
mismatches:

```sh
pip install -e . pyinstaller
pyinstaller --clean --noconfirm FileJunction.spec
./dist/FileJunction-x86_64
```

## Usage

Shortcuts: Ctrl+K quick connect, Ctrl+N new, F5 copy to other pane, F7 new folder, F2 rename,
Del delete, Alt+Enter properties, Ctrl+H hidden files, Ctrl+F search.

Paste an address into the sidebar search or the connection editor to prefill it, e.g.
`sftp://me@host`, `smb://nas/share`, or `\\nas\share`.

**Permissions:** the file lists show Permissions, Owner and Access columns. Alt+Enter (or
right-click > Properties) opens details and *Check my access*, which asks the server directly what
you can read and edit.

**Secrets:** saved passwords and NTLM hashes are kept in `~/.config/filejunction/secrets.json`
(plain text, mode 0600), separate from `connections.json`. Neither file is committed.

## Develop

```sh
pip install pytest pyftpdlib wsgidav cheroot "moto[server]"
pytest                   # 30 tests, each against a real in-process server
```

## Releases

Pushing a `v*` tag runs `.github/workflows/release.yml`, which builds a self-contained executable on
Ubuntu and attaches it to a GitHub Release:

```sh
git tag v0.1.0 && git push origin v0.1.0
```
