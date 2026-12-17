"""Run the pilot UI against a mock backend:  .venv\\Scripts\\python -m src.ui.pilot"""
import sys

from PyQt6.QtWidgets import QApplication

from src.ui import theme
from src.ui.controller import MockController
from src.ui.window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    theme.setup_app(app)
    app.setStyleSheet(theme.build_qss())
    win = MainWindow(MockController())
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
