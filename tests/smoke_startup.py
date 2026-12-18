"""Teste de fumaça: constrói a janela principal e abre a janela Opções sem hardware de áudio."""
import os
import tempfile
from pathlib import Path

import sys
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Isola configurações e registros do usuário durante o teste.
_test_home = tempfile.TemporaryDirectory(prefix="mga-smoke-")
os.environ["APPDATA"] = _test_home.name
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication, QCheckBox, QPushButton
from app_gui import MainWindow
from engine import Engine
from settings import Settings, data_dir
import themes


def main():
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    settings = Settings(Path(_test_home.name) / "config.json")
    themes.apply_theme(app, settings.data.get("theme"))

    engine = Engine("ffmpeg", event_log=data_dir() / "smoke-eventos.log")
    window = None
    try:
        # A construção executa _build_ui(), _build_pages() e configura os diálogos.
        window = MainWindow(settings, engine)
        assert "opts" in window._pages, "A janela Opções não foi registrada."
        window.open_page("opts")
        app.processEvents()
        assert window._pages["opts"].isVisible(), "A janela Opções não abriu."
        option_checks = {
            check.text() for check in window._pages["opts"].findChildren(QCheckBox)
        }
        assert option_checks == {
            "Iniciar o MGA Encoder junto com o Windows",
            "Ao iniciar com o Windows, abrir minimizado na bandeja do sistema",
            "Iniciar automaticamente as estações ao detectar sinal de áudio",
        }, f"Opções de inicialização inesperadas: {option_checks}"
        assert "proc" in window._pages, "A janela de processamento não foi registrada."
        proc_page = window._pages["proc"]
        buttons = {button.text() for button in proc_page.findChildren(QPushButton)}
        assert any("Adicionar VST2 (.dll)" in label for label in buttons), "O botão para adicionar VST2 não está visível."
        assert any("Adicionar VST3 (pasta .vst3)" in label for label in buttons), "O botão para adicionar VST3 não está visível."
        assert any("Abrir janela de configuração do plugin" in label for label in buttons), "O botão para abrir a janela do plugin não está visível."
        window.open_page("proc")
        app.processEvents()
        assert proc_page.isVisible(), "A janela de processamento não abriu."
        print("OK: interface, processamento e controles VST2/VST3 disponíveis.")
    finally:
        if window is not None:
            window._quitting = True
            window.close()
            app.processEvents()
        else:
            engine.close()
        _test_home.cleanup()


if __name__ == "__main__":
    main()
