"""Запуск AI Clips Studio."""
from __future__ import annotations

import logging
import sys
import threading


def main() -> int:
    from app.paths import CONFIG_DIR, ensure_dirs
    ensure_dirs()
    from app.logging_setup import setup_logging
    setup_logging()
    log = logging.getLogger("main")

    from PySide6.QtCore import QLockFile, Qt
    from PySide6.QtWidgets import QApplication, QMessageBox

    from app import APP_NAME, __version__
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    app.setAttribute(Qt.AA_DontShowIconsInMenus, False)

    lock = QLockFile(str(CONFIG_DIR / "app.lock"))
    wait_ms = 20000 if "--after-update" in sys.argv else 100  # после обновления ждём закрытия старой копии
    if not lock.tryLock(wait_ms):
        QMessageBox.information(None, APP_NAME, "Программа уже запущена.")
        return 0

    from app.config import settings
    from frontend import theme
    app.setStyleSheet(theme.qss(settings.get("ui", "accent") or theme.ACCENT))
    app.setWindowIcon(theme.app_icon())

    # регистрируем обработчики задач и запускаем очередь
    import backend.pipeline  # noqa: F401
    import backend.publisher  # noqa: F401
    from backend.jobs import jobs
    from backend.maintenance import cleanup_old_originals, cleanup_temp

    def housekeeping():
        try:
            cleanup_temp()
            cleanup_old_originals()
        except Exception:
            log.exception("Ошибка очистки")

    threading.Thread(target=housekeeping, daemon=True).start()
    jobs.start()

    from frontend.main_window import MainWindow
    win = MainWindow()
    win.show()
    win.check_updates_on_start()
    log.info("%s %s запущен", APP_NAME, __version__)
    code = app.exec()
    lock.unlock()
    return code


if __name__ == "__main__":
    sys.exit(main())
