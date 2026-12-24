from __future__ import annotations

import sys


def main() -> int:
    from PySide6.QtWidgets import QApplication
    app = QApplication(sys.argv)
    app.setApplicationName("FileJunction")
    app.setStyle("Fusion")
    from .store import ConnectionStore
    from .ui.main_window import MainWindow
    w = MainWindow(ConnectionStore())
    w.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
