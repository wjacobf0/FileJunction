# FileJunction

Connection manager and dual-pane file browser for Linux: SFTP, SMB (password or NTLM hash), FTP/FTPS, WebDAV, S3, plus SSH/RDP/VNC launchers.

    pip install -e .
    filejunction            # or: python -m filejunction

Shortcuts: Ctrl+K quick connect, Ctrl+N new, F5 copy to other pane, F7 new folder, F2 rename, Del delete, Ctrl+H hidden files, Ctrl+F search.
Saved passwords/hashes are kept in `~/.config/filejunction/secrets.json` (plain text, mode 0600), separate from `connections.json`. Run tests: `pytest tests`.

Permissions: the file lists show a Permissions, Owner and Access column. Alt+Enter (or right-click > Properties) opens details and *Check my access*, which asks the server directly what you can read and edit.
