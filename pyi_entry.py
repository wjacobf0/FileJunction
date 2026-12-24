"""PyInstaller entry point. Uses absolute imports so it runs as a standalone script."""
from filejunction.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
