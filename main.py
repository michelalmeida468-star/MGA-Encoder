import os
import sys

if "--plugin-host" in sys.argv:                     # processo auxiliar de plugins (sem interface do programa)
    from pluginhost import run_host
    i = sys.argv.index("--plugin-host")
    run_host(sys.argv[i + 1], sys.argv[i + 2])
    sys.exit(0)

from PySide6.QtCore import QSharedMemory, Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from app_gui import MainWindow
from engine import Engine
import themes
from settings import Settings, data_dir


def resource(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("MGA Encoder")
    for eff in (Qt.UI_AnimateMenu, Qt.UI_FadeMenu, Qt.UI_AnimateCombo, Qt.UI_AnimateTooltip, Qt.UI_FadeTooltip,
                Qt.UI_AnimateToolBox):
        app.setEffectEnabled(eff, False)                  # sem animações: interface mais leve
    app.setStyle("Fusion")
    settings = Settings()
    themes.apply_theme(app, settings.data.get("theme"))
    app.setQuitOnLastWindowClosed(False)

    # Só uma cópia por vez (evita abrir duas vezes se o Windows e o usuário iniciarem o app)
    guard = QSharedMemory("MGAEncoder-single-instance-guard")
    if not guard.create(1):
        if "--minimized" not in sys.argv:
            QMessageBox.information(None, "MGA Encoder",
                                    "O MGA Encoder já está em execução.\n"
                                    "Procure o ícone na bandeja do sistema (perto do relógio).")
        sys.exit(0)

    ffmpeg = resource("ffmpeg.exe")
    if not os.path.exists(ffmpeg):
        ffmpeg = "ffmpeg"
    win = MainWindow(settings, Engine(ffmpeg, event_log=data_dir() / "eventos.log"))
    if "--minimized" in sys.argv:                        # início com o Windows: fica na bandeja
        if not QSystemTrayIcon.isSystemTrayAvailable():
            win.showMinimized()
    else:
        win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
