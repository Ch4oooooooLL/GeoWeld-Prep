from __future__ import annotations

import sys

from geoweld_prep.bootstrap import prepare_runtime


def main() -> int:
    repo_root = prepare_runtime()
    from PySide6.QtWidgets import QApplication, QMessageBox

    from geoweld_prep.config import load_config
    from geoweld_prep.ui import MainWindow
    from geoweld_prep.utils.logging import configure_logging

    configure_logging(repo_root / "logs" / "application.log")
    application = QApplication(sys.argv)
    application.setApplicationName("GeoWeld Prep")
    application.setOrganizationName("GeoWeld")
    try:
        window = MainWindow(load_config())
        window.show()
        return application.exec()
    except Exception as exc:
        QMessageBox.critical(None, "GeoWeld Prep startup failed", str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

