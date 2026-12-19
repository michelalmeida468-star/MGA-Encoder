import os
import sys
import faulthandler
import threading
import traceback

if "--plugin-host" in sys.argv:                     # processo auxiliar de plugins (sem interface do programa)
    # O auxiliar precisa registrar suas próprias exceções: ele não passa por main().
    try:
        from settings import data_dir
        _host_log_path = data_dir() / "vst_host.log"
        _host_log_path.parent.mkdir(parents=True, exist_ok=True)
        _host_log = _host_log_path.open("a", encoding="utf-8", buffering=1)
        sys.stdout = _host_log
        sys.stderr = _host_log
        print(f"\\n===== AUXILIAR VST iniciado {__import__('time').strftime('%Y-%m-%d %H:%M:%S')} =====")
        from pluginhost import run_host
        i = sys.argv.index("--plugin-host")
        run_host(sys.argv[i + 1], sys.argv[i + 2])
        print("Auxiliar VST encerrado normalmente.")
    except BaseException:
        traceback.print_exc()
        raise
    finally:
        try:
            _host_log.flush()
            _host_log.close()
        except Exception:
            pass
    sys.exit(0)

from PySide6.QtCore import QSharedMemory, Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from app_gui import MainWindow
from engine import Engine
import themes
from settings import Settings, data_dir

_CRASH_LOG = None


def install_crash_diagnostics():
    """Registra falhas fatais e solicita ao Windows a retomada após crash."""
    global _CRASH_LOG
    try:
        path = data_dir() / "crash.log"
        if path.exists() and path.stat().st_size > 2 * 1024 * 1024:
            rotated = path.with_suffix(".previous.log")
            try:
                if rotated.exists():
                    rotated.unlink()
                path.replace(rotated)
            except OSError:
                pass
        _CRASH_LOG = path.open("a", encoding="utf-8", buffering=1)
        faulthandler.enable(file=_CRASH_LOG, all_threads=True)

        def report_exception(exc_type, exc_value, exc_tb):
            _CRASH_LOG.write("\\n===== EXCEÇÃO NÃO TRATADA =====\\n")
            traceback.print_exception(exc_type, exc_value, exc_tb, file=_CRASH_LOG)
            _CRASH_LOG.flush()
            sys.__excepthook__(exc_type, exc_value, exc_tb)

        sys.excepthook = report_exception

        def report_thread_exception(args):
            _CRASH_LOG.write(f"\\n===== FALHA NA THREAD {args.thread.name if args.thread else 'desconhecida'} =====\\n")
            traceback.print_exception(args.exc_type, args.exc_value, args.exc_traceback, file=_CRASH_LOG)
            _CRASH_LOG.flush()

        threading.excepthook = report_thread_exception
    except Exception:
        pass

    if sys.platform == "win32":
        try:
            import ctypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            register_restart = kernel32.RegisterApplicationRestart
            register_restart.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong]
            register_restart.restype = ctypes.c_long
            result = register_restart(None, 0)
            if result != 0 and _CRASH_LOG:
                _CRASH_LOG.write(f"RegisterApplicationRestart falhou: HRESULT 0x{result & 0xffffffff:08X}\\n")
        except Exception as exc:
            if _CRASH_LOG:
                _CRASH_LOG.write(f"Não foi possível registrar retomada do Windows: {exc}\\n")


def resource(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def main():
    install_crash_diagnostics()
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
