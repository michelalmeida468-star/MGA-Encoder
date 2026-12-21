"""Interface gráfica (PySide6)."""
import os
import collections
import faulthandler
import queue
import sys
import threading
import time

from PySide6.QtCore import QEvent, QByteArray, QRect, Qt, QTimer
from PySide6.QtGui import (QColor, QGuiApplication)
from PySide6.QtWidgets import (
    QApplication, QInputDialog, QLabel,
    QMainWindow, QMessageBox, QSystemTrayIcon,
)

import alerts
import dsp
import themes
from version import __version__
from engine import list_input_devices, list_output_devices, loopback_available, recover_interrupted_recordings, diagnose_recording_history
from settings import (data_dir, get_windows_startup, set_windows_startup)


from ui_common import (QCheckBox, _AUDIO_DEVICE_CACHE, _IO_POOL, _PluginJob, _PluginJobSignals, resource, make_icon, validate_dest, WatermarkPage, SERVER_TYPES, SERVER_SHORT, SAMPLERATES, FORMAT_SHORT, FORMATS, BITRATES, _station_vst_configs_equal)  # noqa: F401
from dest_dialog import DestDialog  # noqa: F401
from main_ui import UiBuildMixin
from main_stations import StationsMixin
from main_vst import VstMixin

# =============================================================================== janela principal
class MainWindow(UiBuildMixin, StationsMixin, VstMixin, QMainWindow):
    def __init__(self, settings, engine):
        super().__init__()
        self.s, self.cfg, self.engine = settings, settings.data, engine
        self.chain = engine.chain
        self._migrate_station_sources()
        self._loading = False
        self._plugins_loading = False
        self._quitting = False
        self._tbl_loading = False
        self._live_prev = None
        self._rates = {}
        self._bg_done = queue.Queue()
        self._log_backlog = collections.deque(maxlen=500)
        self._tray_told = False
        self._last_maint = 0.0
        self._maintenance_job_busy = False
        self._last_station_ui_refresh = 0.0
        self._last_gui_tick = time.monotonic()
        self._hang_reported = False
        self._hang_watchdog_stop = threading.Event()
        self._hang_watchdog_thread = threading.Thread(
            target=self._watch_gui_hangs, name="MGA-GUI-HangWatchdog", daemon=True
        )
        self._hang_watchdog_thread.start()
        self._ed_prev = False
        self._cpu_prev = (time.process_time(), time.time())
        self._ev_shown = (None, -1)
        self.theme = themes.get(self.cfg.get("theme"))
        self.setWindowTitle(f"MGA Encoder {__version__}")
        self.resize(1100, 720)
        # Permite redimensionar a janela também na vertical; os painéis internos
        # têm limites próprios para evitar que os controles sejam esmagados.
        self.setMinimumSize(700, 480)
        self._build_ui()
        self._build_tray()
        self._recovery_save_timer = QTimer(self)
        self._recovery_save_timer.setSingleShot(True)
        self._recovery_save_timer.timeout.connect(self._save_recovery_ui_checkpoint)
        self.write_ui()
        self._load_plugins()
        self._refresh_profiles(select=self.s.active_profile)
        self._refresh_table()
        self._apply_dsp()
        self._apply_output_gain()
        self._start_station_previews()
        if self.cfg.get("auto_start_on_signal"):
            self._apply_source()
        self._restore_geometry()
        self.alerts = alerts.AlertManager(self.engine, lambda: self.cfg, self._tray_alert, self._log_line)
        self.lb_cpu = QLabel("")
        self.lb_cpu.setObjectName("hint")
        self.statusBar().addPermanentWidget(self.lb_cpu)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(100)
        # Animação dos VUs independente da coleta de telemetria (10 Hz).
        # Só medidores visíveis são redesenhados; as partes fixas usam cache.
        self.vu_animation_timer = QTimer(self)
        self.vu_animation_timer.setTimerType(Qt.PreciseTimer)   # o padrão (Coarse) oscila ±15 ms no Windows
        self.vu_animation_timer.timeout.connect(self._animate_vus)
        self.vu_animation_timer.start(25)                       # 40 FPS
        # Checkpoint periódico: consulta estados VST fora da thread gráfica.
        self._recovery_checkpoint_busy = False
        self._recovery_checkpoint_timer = QTimer(self)
        self._recovery_checkpoint_timer.timeout.connect(self._start_recovery_checkpoint)
        self._recovery_checkpoint_timer.start(15000)
        # (a roda do mouse rolar a página em vez de mexer nos campos agora é feito dentro de cada campo,
        #  em widgets.py; não há mais filtro de eventos em Python no aplicativo inteiro)
        recovered, recovery_skipped = recover_interrupted_recordings()
        if recovered:
            lines = [f"{item['station_name']}: {item['path']}" for item in recovered]
            self._log_line(f"Recuperação automática: {len(recovered)} gravação(ões) WAV finalizada(s) após encerramento inesperado.")
            QMessageBox.information(self, "Gravações recuperadas",
                "O MGA Encoder encontrou gravações interrompidas e recuperou seus cabeçalhos WAV.\n\n" +
                "\n".join(lines[:8]) + ("\n…" if len(lines) > 8 else "") +
                "\n\nOs arquivos podem ser reproduzidos normalmente; o trecho final ainda pode estar incompleto.")
        if recovery_skipped:
            self._log_line(f"Recuperação de gravação: {len(recovery_skipped)} arquivo(s) não puderam ser finalizados automaticamente.")
        # Auditoria automática, somente leitura, dos WAVs conhecidos pelo histórico.
        try:
            wav_reports = diagnose_recording_history()
            wav_issues = [item for item in wav_reports if item.get("status") != "íntegro"]
            self._log_line(f"Diagnóstico WAV: {len(wav_reports) - len(wav_issues)} íntegro(s), {len(wav_issues)} com inconsistências.")
            if wav_issues:
                lines = []
                for item in wav_issues[:8]:
                    size_mb = item.get("size_bytes", 0) / (1024 * 1024)
                    duration = max(0, int(item.get("duration_seconds", 0)))
                    mm, ss = divmod(duration, 60)
                    lines.append(f"{item.get('station_name', 'Estação')} · {item.get('status', 'inconsistente')}\n"
                                 f"{item.get('path', '')}\n"
                                 f"Tamanho: {size_mb:.2f} MB · Duração legível: {mm:02d}:{ss:02d}\n"
                                 f"- " + "\n- ".join(item.get("issues", [])[:3]))
                QMessageBox.warning(self, "Diagnóstico de gravações WAV",
                    "Foram encontradas gravações que merecem verificação. Os arquivos não foram alterados.\n\n" +
                    "\n\n".join(lines) + ("\n\nOutros arquivos também apresentam alertas." if len(wav_issues) > 8 else ""))
        except Exception as exc:
            self._log_line(f"Não foi possível executar o diagnóstico WAV: {exc}")
        if self.s.load_error:
            self._log_line("[Recuperação] " + self.s.load_error)
            QMessageBox.warning(self, "Recuperação das configurações", self.s.load_error)
        if self.cfg.get("resume_on_launch") and self.cfg.get("resume_destination_ids"):
            QTimer.singleShot(1800, self._resume_interrupted_destinations)
        elif self.cfg.get("connect_on_open"):
            QTimer.singleShot(1500, lambda: self.start_all(auto=True))

    # ================================================================ config <-> UI
    def write_ui(self):
        c, self._loading = self.cfg, True
        if sys.platform == "win32":                      # o registro manda (o instalador também grava lá)
            on, minimized = get_windows_startup()
            c["start_with_windows"] = on
            c["start_minimized"] = minimized if on else False
        self.cb_theme.setCurrentIndex(max(0, self.cb_theme.findText(c.get("theme") or themes.DEFAULT_THEME)))
        self.rb_out.setChecked(c["input_source"] == "output")
        self.rb_in.setChecked(c["input_source"] != "output")
        self._refresh_devices(restart=False)
        self.cb_meter_mode.setCurrentIndex(max(0, self.cb_meter_mode.findData(c.get("meter_mode", "peak"))))
        self.sp_lufs_target.setValue(float(c.get("lufs_target", -16.0)))
        self._meter_mode_changed()
        self._lufs_target_changed(self.sp_lufs_target.value())
        self.sp_gain.setValue(float(c["input_gain_db"]))
        self.sp_output_gain.setValue(float(c.get("output_gain_db", 0)))
        self.chk_auto.setChecked(bool(c["auto_start_on_signal"]))
        self.chk_win.setChecked(bool(c["start_with_windows"]))
        self.chk_min.setChecked(bool(c["start_minimized"]))
        self.chk_min.setEnabled(bool(c["start_with_windows"]))
        if c.get("light_mode") is None:                         # automático: computadores com poucos núcleos usam o modo leve
            c["light_mode"] = (os.cpu_count() or 2) <= 2
        self.chk_vst.setChecked(bool(c["vst_enabled"]))
        self._write_alerts()
        self._loading = False
        self._apply_auto()

    def _meter_mode_changed(self, *_):
        mode = self.cb_meter_mode.currentData() or "peak"
        self.cfg["meter_mode"] = mode
        engine_obj = getattr(self, "engine", None)
        if engine_obj is not None:
            engine_obj.meter_mode = mode

    def _lufs_target_changed(self, value):
        value = float(value)
        self.cfg["lufs_target"] = value
        engine_obj = getattr(self, "engine", None)
        if engine_obj is not None:
            engine_obj.lufs_target = value
        presets = getattr(self, "cb_lufs_preset", None)
        if presets is not None:
            idx = presets.findData(value)
            presets.blockSignals(True)
            presets.setCurrentIndex(idx if idx >= 0 else presets.findData(None))
            presets.blockSignals(False)

    def read_ui(self):
        self._read_alerts()
        c = self.cfg
        c.update(
            meter_mode=self.cb_meter_mode.currentData() or "peak",
            lufs_target=float(self.sp_lufs_target.value()),
            theme=self.cb_theme.currentText(),
            input_source="output" if self.rb_out.isChecked() else "input",
            input_device=self.cb_device.currentText(), output_device=self.cb_outdev.currentText(),
            input_gain_db=self.sp_gain.value(), output_gain_db=self.sp_output_gain.value(),
            auto_start_on_signal=self.chk_auto.isChecked(), start_with_windows=self.chk_win.isChecked(),
            start_minimized=self.chk_min.isChecked(), vst_enabled=self.chk_vst.isChecked(),
        )

    def _splitter_moved(self, *_):
        # Evita gravar configurações repetidamente enquanto o usuário arrasta a divisória.
        if not hasattr(self, "_splitter_save_timer"):
            self._splitter_save_timer = QTimer(self)
            self._splitter_save_timer.setSingleShot(True)
            self._splitter_save_timer.timeout.connect(self.save)
        self._splitter_save_timer.start(500)

    def save(self):
        self.read_ui()
        if not self._plugins_loading:
            self.cfg["vst_plugins"] = self.chain.to_config()
        try:
            page_geometries = dict(self.cfg.get("page_geoms", {}))
            for key, dialog in self._pages.items():
                try:
                    if dialog.isVisible() and dialog.width() >= 560 and dialog.height() >= 420:
                        page_geometries[key] = bytes(dialog.saveGeometry().toBase64()).decode()
                except (RuntimeError, AttributeError):
                    continue
            self.cfg["page_geoms"] = page_geometries
            self.cfg["window_geometry"] = bytes(self.saveGeometry().toBase64()).decode()
            if hasattr(self, "splitter"):
                self.cfg["splitter_sizes_columns"] = [int(x) for x in self.splitter.sizes()]
        except Exception:
            pass
        # Atualiza também o perfil ativo: alterações feitas nele sobrevivem ao reinício.
        if self.s.active_profile and self.s.active_profile in self.s.profiles:
            self.s.save_profile(self.s.active_profile)
        self.s.save()

    def _navigate_main(self, index):
        self.main_tabs.setCurrentIndex(index)
        self._sync_main_navigation(index)

    def _sync_main_navigation(self, index):
        mapping = {2: self.nav_themes, 0: self.nav_stations, 1: self.nav_settings}
        for button in (self.nav_themes, self.nav_stations, self.nav_settings):
            button.setChecked(button is mapping.get(index))

    # ================================================================ aparência
    def _theme_chosen(self):
        name = self.cb_theme.currentText()
        self.cfg["theme"] = name
        self.theme = themes.apply_theme(QApplication.instance(), name)
        for m in (self.meter,):
            m.bg = QColor(self.theme["meter_bg"])
            m.update()
        self._update_table_cells()
        self._rebuild_station_cards()
        self._update_table_cells()
        self._update_status(force=True)
        self.save()

    def _default_rect(self):
        a = QGuiApplication.primaryScreen().availableGeometry()
        w = min(900, int(a.width() * 0.82))
        h = min(650, int(a.height() * 0.82))
        return QRect(a.x() + (a.width() - w) // 2, a.y() + (a.height() - h) // 2, w, h)

    def _reset_window(self):
        if self.isMaximized() or self.isFullScreen():
            self.showNormal()
        self.setGeometry(self._default_rect())


    def _restore_geometry(self):
        """Migra uma única vez para a janela inicial compacta; depois respeita o redimensionamento salvo."""
        if not self.cfg.get("compact_window_migrated", False):
            self.setGeometry(self._default_rect())
            self.cfg["compact_window_migrated"] = True
            return
        saved = self.cfg.get("window_geometry", "")
        ok = False
        if saved:
            try:
                ok = self.restoreGeometry(QByteArray.fromBase64(saved.encode()))
            except Exception:
                ok = False
            fg = self.frameGeometry()
            screens = [sc.availableGeometry() for sc in QGuiApplication.screens()]
            if not any(a.intersects(fg) for a in screens) or (not self.isMaximized() and fg.height() > max(a.height() for a in screens) + 40):
                ok = False
        if not ok:
            self.setGeometry(self._default_rect())


    # ================================================================ fonte de áudio / processamento
    def _refresh_devices(self, restart=True):
        cur_in = self.cfg.get("input_device") or self.cb_device.currentText()
        cur_out = self.cfg.get("output_device") or self.cb_outdev.currentText()
        self.cb_device.clear()
        input_devices = list_input_devices()
        _AUDIO_DEVICE_CACHE["input"] = input_devices
        for label, _ in input_devices:
            self.cb_device.addItem(label)
        self.cb_outdev.clear()
        output_devices = list_output_devices()
        _AUDIO_DEVICE_CACHE["output"] = output_devices
        for label, _ in output_devices:
            self.cb_outdev.addItem(label)
        for cb, cur in ((self.cb_device, cur_in), (self.cb_outdev, cur_out)):
            i = cb.findText(cur)
            if i >= 0:
                cb.setCurrentIndex(i)
        ok = loopback_available() and self.cb_outdev.count() > 0
        self.rb_out.setEnabled(ok)
        self.cb_outdev.setEnabled(ok)
        if not ok:
            self.lb_out_note.setText("Captura da saída indisponível nesta instalação (precisa do Windows e do "
                                     "componente PyAudioWPatch). Use uma entrada como “Mixagem estéreo” ou um cabo virtual.")
            if self.rb_out.isChecked():
                self.rb_in.setChecked(True)
        if restart:
            self._apply_source()

    def _schedule_recovery_save(self):
        if getattr(self, "_loading", False) or not hasattr(self, "_recovery_save_timer"):
            return
        self._recovery_save_timer.start(650)

    def _save_recovery_ui_checkpoint(self):
        if self._quitting:
            return
        try:
            self.read_ui()
            if not self._plugins_loading:
                self.cfg["vst_plugins"] = self.chain.to_config(refresh=False)
            if self.s.active_profile and self.s.active_profile in self.s.profiles:
                self.s.save_profile(self.s.active_profile)
            if not self.s.save():
                self._log_line("[Checkpoint] Falha ao gravar configuração: " + self._settings_save_error())
        except Exception as exc:
            self._log_line("[Checkpoint] Falha ao salvar alteração recente: " + str(exc))

    def _apply_source(self, *_):
        """Troca a fonte de áudio ao vivo, sem parar as transmissões."""
        if self._loading:
            return
        kind = "output" if self.rb_out.isChecked() else "input"
        label = self.cb_outdev.currentText() if kind == "output" else self.cb_device.currentText()
        self.cb_device.setEnabled(kind == "input")
        self.cb_outdev.setEnabled(kind == "output" and loopback_available() and self.cb_outdev.count() > 0)
        try:
            self.engine.start_capture(kind, label)
        except Exception as e:
            self.engine.stop_capture()
            self.log.appendPlainText(f"Fonte de áudio indisponível: {e}")
        self._schedule_recovery_save()

    def _apply_gain(self, *_):
        self.engine.proc.set_gain_db(self.sp_gain.value())
        self._schedule_recovery_save()

    def _apply_output_gain(self, *_):
        self.engine.proc.set_output_gain_db(self.sp_output_gain.value())
        self._schedule_recovery_save()

    def _apply_dsp(self, user=False):
        """Mantém o processador interno neutro; o timbre fica a cargo dos plugins VST."""
        if not hasattr(self, "engine"):
            return
        self.engine.proc.set_preset(dsp.NEUTRO)
        self.engine.proc.set_gain_db(self.sp_gain.value())
        self.engine.proc.set_output_gain_db(self.sp_output_gain.value())

    def _apply_auto(self, *_):
        enabled = self.chk_auto.isChecked()
        # Mantém os parâmetros de detecção internos e fixos: a tela oferece
        # somente a opção simples de ligar/desligar o início por sinal.
        thr = float(self.cfg.get("signal_threshold_db", -45))
        hold_ms = int(self.cfg.get("signal_hold_ms", 500))
        self.cfg["auto_start_on_signal"] = enabled
        self.engine.auto_cfg = {"enabled": enabled, "threshold": thr,
                                "hold": hold_ms / 1000.0}
        self.meter.threshold = thr if enabled else None
        if enabled and not self.engine.capturing:
            self._apply_source()
        elif not enabled and self.engine.capturing:
            self.engine.stop_capture()
        if not self._loading:
            self.s.save()

    def _light_toggled(self, on):
        if not self._loading:
            self.cfg["light_mode"] = bool(on)
            self._apply_timer_interval()

    def _apply_startup(self, *_):
        if self._loading:
            return
        enabled = self.chk_win.isChecked()
        minimized = self.chk_min.isChecked() if enabled else False
        self.chk_min.setEnabled(enabled)
        if not enabled:
            self.chk_min.blockSignals(True)
            self.chk_min.setChecked(False)
            self.chk_min.blockSignals(False)
        ok, err = set_windows_startup(enabled, minimized)
        if not ok:
            QMessageBox.warning(self, "Início com o Windows", f"Não foi possível configurar: {err}")
            return
        self.cfg["start_with_windows"] = enabled
        self.cfg["start_minimized"] = minimized
        self.s.save()

    # ================================================================ loop de atualização
    def _ui_visible(self):
        return self.isVisible() and not self.isMinimized()

    def _apply_timer_interval(self):
        if not hasattr(self, "timer"):
            return
        """Janela visível: atualiza rápido; escondida na bandeja: quase nada (deixa o computador livre)."""
        if not self._ui_visible():
            ms = 1000
        else:
            # A telemetria de cartões não precisa acompanhar o relógio de áudio.
            # Menos ciclos de widgets reduz custo acumulado em sessões longas.
            ms = 500 if self.cfg.get("light_mode") else 250
        if self.timer.interval() != ms:
            self.timer.setInterval(ms)
        self.engine.process_when_idle = self._ui_visible()      # escondida na bandeja e sem transmitir: não gasta CPU à toa

    def showEvent(self, ev):
        super().showEvent(ev)
        self._apply_timer_interval()
        # Reapresenta no painel geral os eventos acumulados enquanto a janela
        # esteve minimizada/oculta, mantendo o mesmo histórico do log principal.
        while self._log_backlog:
            self._append_event_line(self._log_backlog.popleft())

    def hideEvent(self, ev):
        super().hideEvent(ev)
        self._apply_timer_interval()

    def _schedule_plugin_maintenance(self):
        """Vigia VST global e de todas as estações fora da thread gráfica."""
        if self._maintenance_job_busy or self._quitting:
            return
        chains = [self.chain]
        chains.extend(d.station_vst for d in list(self.engine.dests.values())
                      if d.station_vst is not None)
        unique = []
        seen = set()
        for chain in chains:
            if id(chain) not in seen:
                seen.add(id(chain))
                unique.append(chain)
        self._maintenance_job_busy = True

        def maintain_all():
            for chain in unique:
                if self._quitting:
                    break
                if chain is self.chain or any(
                    d.station_vst is chain for d in list(self.engine.dests.values())
                ):
                    chain.maintain()

        job = _PluginJob(maintain_all)

        def finished(_result, error):
            self._maintenance_job_busy = False
            if error is not None and not self._quitting:
                self._log_line("[VST] Falha na rotina de recuperação: " + str(error))

        job.signals.finished.connect(finished)
        _IO_POOL.start(job)

    def _animate_vus(self):
        """Interpolação visual a ~30 FPS, sem trabalho quando a janela está oculta."""
        # Lê o pico máximo acumulado desde o quadro anterior (não a amostra do último bloco),
        # mesmo com a janela oculta, para não acender um pico antigo ao reaparecer.
        in_pk, out_pk = self.engine.consume_vu()
        peaks = {sid: d.consume_vu_peak() for sid, d in list(self.engine.dests.items())}
        if not self.isVisible():
            return
        meter = getattr(self, "meter", None)
        if meter is not None and meter.isVisible():
            meter.set_levels(out_pk[0], out_pk[1], in_pk[0], in_pk[1])
            meter.advance()
        for sid, visual in getattr(self, "_station_visual_refs", {}).items():
            lv = peaks.get(sid, [-90.0, -90.0])
            for key in ("vu_meter", "mini_vu"):
                widget = visual.get(key)
                if widget is not None and widget.isVisible():
                    widget.set_levels(lv[0], lv[1])
                    widget.advance()

    def _watch_gui_hangs(self):
        """Registra pilhas de todas as threads se o loop gráfico parar de responder."""
        while not self._hang_watchdog_stop.wait(5.0):
            stalled = time.monotonic() - self._last_gui_tick
            if stalled < 15.0 or self._hang_reported or self._quitting:
                continue
            self._hang_reported = True
            try:
                path = data_dir() / "hang.log"
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8") as stream:
                    stream.write(
                        f"\n===== INTERFACE SEM RESPONDER por {stalled:.1f}s "
                        f"({time.strftime('%Y-%m-%d %H:%M:%S')}) =====\n"
                    )
                    stream.write(f"Threads ativas: {len(threading.enumerate())}\n")
                    faulthandler.dump_traceback(file=stream, all_threads=True)
                    stream.flush()
            except Exception:
                pass

    def _tick(self):
        self._last_gui_tick = time.monotonic()
        self._hang_reported = False
        e = self.engine
        visible = self._ui_visible()
        # ---- sempre (barato): tarefas em segundo plano, vigilância dos plugins, início automático, bandeja
        while True:
            try:
                cb, res = self._bg_done.get_nowait()
            except queue.Empty:
                break
            cb(res)
        now = time.time()
        if now - self._last_maint > 2.0:
            self._last_maint = now
            self._schedule_plugin_maintenance()
            ed = any(it.get("editor_open") for it in self.chain.items)
            if ed != self._ed_prev:
                self._ed_prev = ed
                if visible:
                    self._vst_refresh(select=self.vst_list.currentRow())
        self.alerts.check()
        run = [d for d in e.dests.values() if d.running]
        live = [d for d in run if d.connected]
        total = sum(d.listeners for d in run if d.listeners is not None)
        have = any(d.listeners is not None for d in run)
        for c in self._dests():
            d = e.dests.get(c["id"])
            if d and d.running:
                c["peak"] = max(c.get("peak", 0), d.listeners or 0, d.server_peak or 0)
        best = max(self.cfg["peak_listeners"], total)
        self.cfg["peak_listeners"] = best
        self._sample_rates()
        state = (bool(run), len(live))
        if state != self._live_prev:
            self._live_prev = state
            ic = make_icon(bool(live))
            self.tray.setIcon(ic)
            self.setWindowIcon(ic)
            self.tray.setToolTip(f"MGA Encoder — {len(live)} de {len(run)} transmissões no ar" if run
                                 else "MGA Encoder — parado")
        if e.auto_start_request:
            e.auto_start_request = False
            # start_all ignora estações que já estão transmitindo e inicia somente
            # as elegíveis ainda paradas; não reinicia fluxos existentes.
            self._log_line("Sinal de áudio detectado — verificando estações pendentes.")
            self.start_all(auto=True)
        if not visible:                                   # escondida: guarda o log e não desenha nada
            while True:
                try:
                    self._log_backlog.append(e.log_q.get_nowait())
                except queue.Empty:
                    break
            return
        # ---- só com a janela visível
        while True:
            try:
                event_line = e.log_q.get_nowait()
                self._append_event_line(event_line)
            except queue.Empty:
                break
        self.sp_gain.set_level(max(e.in_level))
        self.sp_output_gain.set_level(max(e.level))
        if run:
            self.lb_state.setText("● AO VIVO" if live else "● CONECTANDO")
            self.lb_state.setStyleSheet(f"color:{self.theme['bad'] if live else self.theme['warn']}")
            self.lb_status.setText(run[0].status if len(run) == 1 else f"{len(live)} de {len(run)} transmissões no ar")
            s = int(now - min(d.started_at for d in run if d.started_at))
            self.lb_uptime.setText(f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}")
        else:
            self.lb_state.setText("● PARADO")
            self.lb_state.setStyleSheet(f"color:{self.theme['muted']}")
            waiting = e.auto_cfg["enabled"] and e.armed and e.capturing
            self.lb_status.setText("Aguardando sinal de áudio…" if waiting else
                                   ("" if e.capturing else "Sem entrada de áudio"))
            self.lb_uptime.setText("00:00:00")
        self.lb_listeners.setText(str(total) if have else "—")
        self.lb_peak.setText(str(best) if best else "—")
        if self.chain.active():
            self.lb_vst_state.setText(f"<span style='color:{self.theme['good']}'>● Plugins processando o áudio ao vivo — "
                                      f"compare os medidores ENTRADA e SAÍDA.</span>")
        elif any(it.get("hid") for it in self.chain.items):
            self.lb_vst_state.setText(f"<span style='color:{self.theme['warn']}'>○ Plugins carregados, mas desligados "
                                      f"(marque a caixinha de cada plugin e “Ativar plugins”).</span>")
        else:
            self.lb_vst_state.setText("")
        # Cartões, textos, estilos, LUFS e VUs são atualizados em lote a
        # cada 500 ms, não em todo ciclo de telemetria. Evita duplicar trabalho
        # de interface durante horas de execução maximizada.
        if now - self._last_station_ui_refresh >= 0.5:
            self._last_station_ui_refresh = now
            self._update_table_cells()
        if self._pages["status"].isVisible():
            self._update_status()
        if now - self._cpu_prev[1] >= 2.0:                # uso de CPU do próprio programa (ajuda a diagnosticar)
            pt = time.process_time()
            pct = (pt - self._cpu_prev[0]) / (now - self._cpu_prev[1]) * 100 / max(1, os.cpu_count() or 1)
            self._cpu_prev = (pt, now)
            self.lb_cpu.setText(f"CPU do programa: {pct:.1f}% do processador")

    def _tray_alert(self, title, body):
        self.tray.showMessage(title, body, QSystemTrayIcon.Warning, 10000)

    def _append_event_line(self, text):
        """Entrega um evento aos dois históricos visíveis, sem duplicar o encaminhamento."""
        self.log.appendPlainText(str(text))
        if hasattr(self, "dashboard_events"):
            self.dashboard_events.appendPlainText(str(text))

    def _log_line(self, text):
        if self._ui_visible():
            self._append_event_line(text)
        else:
            self._log_backlog.append(str(text))

    def _reset_peak(self):
        self.cfg["peak_listeners"] = 0
        for c in self._dests():
            c["peak"] = 0

    # ================================================================ perfis
    def _refresh_profiles(self, select=None):
        self.cb_profile.clear()
        self.cb_profile.addItem("— configuração atual —")
        for n in sorted(self.s.profiles):
            self.cb_profile.addItem(n)
        if select:
            self.cb_profile.setCurrentText(select)

    def _profile_save(self):
        name, ok = QInputDialog.getText(self, "Salvar perfil", "Nome do perfil:")
        if ok and name.strip():
            self.save()
            self.s.save_profile(name.strip())
            self.s.active_profile = name.strip()
            self.s.save()
            self._refresh_profiles(select=name.strip())

    def _profile_selected(self, idx):
        name = self.cb_profile.currentText()
        if idx <= 0:
            self.s.active_profile = None
            self.s.save()
            return
        if self.engine.streaming:
            return self._warn("Pare as transmissões antes de trocar de perfil.")
        self.s.load_profile(name)
        self.s.active_profile = name
        self.cfg = self.s.data
        self._migrate_station_sources()
        for _ in list(self.chain.items):
            self.chain.remove(0)
        self.write_ui()
        # O tema também pertence ao perfil: aplica-o imediatamente ao trocar de perfil.
        self.theme = themes.apply_theme(QApplication.instance(), self.cb_theme.currentText())
        for meter in (self.meter,):
            meter.bg = QColor(self.theme["meter_bg"])
            meter.update()
        self._load_plugins()
        self._refresh_table()
        self._apply_dsp()
        self._apply_output_gain()
        if self.cfg.get("auto_start_on_signal"):
            self._apply_source()
        else:
            self.engine.stop_capture()
        self.s.save()

    def _profile_delete(self):
        name = self.cb_profile.currentText()
        if self.cb_profile.currentIndex() > 0:
            self.s.delete_profile(name)
            if self.s.active_profile == name:
                self.s.active_profile = None
            self.s.save()
            self._refresh_profiles()

    # ================================================================ janela / bandeja
    def _show_window(self):
        # Remove o estilo Tool antes de restaurar a janela para que ela volte
        # a aparecer normalmente na barra de tarefas enquanto estiver aberta.
        self.setWindowFlag(Qt.Tool, False)
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def changeEvent(self, ev):
        super().changeEvent(ev)
        # Minimizar pela barra de título/barra de tarefas deve sempre recolher
        # a janela para a bandeja, sem deixar botão na barra de tarefas.
        if (ev.type() == QEvent.Type.WindowStateChange
                and self.isMinimized() and not self._quitting):
            QTimer.singleShot(0, self._to_tray)

    def _to_tray(self):
        if not self.isMinimized() or self._quitting:
            return
        # Sem área de notificação disponível, não esconda a janela:
        # isso evitaria que o usuário conseguisse reabri-la.
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray.show()
        # Qt.Tool retira a janela do agrupamento/botões da barra de tarefas
        # no Windows. O ícone de notificação permanece disponível na bandeja.
        self.setWindowFlag(Qt.Tool, True)
        self.hide()
        self.setWindowState(Qt.WindowNoState)

    def closeEvent(self, ev):
        if not self._quitting and self.engine.streaming and self.tray.isVisible():
            ev.ignore()
            self.hide()
            if not self._tray_told:
                self._tray_told = True
                self.tray.showMessage("MGA Encoder", "As transmissões continuam na bandeja do sistema.",
                                      QSystemTrayIcon.Information, 3000)
            return
        self._cleanup()
        ev.accept()
        QApplication.quit()

    def quit_app(self):
        if self.engine.streaming:
            r = QMessageBox.question(self, "Sair", "Há transmissões no ar. Deseja realmente sair?")
            if r != QMessageBox.Yes:
                return
        self._quitting = True
        self._cleanup()
        QApplication.quit()

    def _cleanup(self):
        self._quitting = True
        if hasattr(self, "_hang_watchdog_stop"):
            self._hang_watchdog_stop.set()
        if hasattr(self, "_recovery_checkpoint_timer"):
            self._recovery_checkpoint_timer.stop()

        # Ao sair normalmente, preserva a sessão que estava efetivamente no ar.
        # O Engine será encerrado abaixo, mas as mesmas estações devem ser retomadas
        # quando o operador abrir o MGA Encoder novamente.
        active_ids = [station_id for station_id, destination in self.engine.dests.items()
                      if destination.running]
        if active_ids:
            self.cfg["resume_destination_ids"] = active_ids
            self.cfg["resume_on_launch"] = True
        elif not self.cfg.get("resume_destination_ids"):
            self.cfg["resume_on_launch"] = False

        # Captura o estado vivo dos plugins de cada estação antes de fechar os hosts.
        # Isso evita depender exclusivamente do checkpoint periódico de 15 segundos.
        configs_by_id = {item.get("id"): item for item in self._dests()}
        for station_id, destination in list(self.engine.dests.items()):
            chain = getattr(destination, "station_vst", None)
            target = configs_by_id.get(station_id)
            if chain is None or target is None:
                continue
            try:
                target["station_vst_plugins"] = chain.to_config(refresh=True)
            except Exception as exc:
                self._log_line(f"[Recuperação] Não foi possível capturar o estado VST de {target.get('name', station_id)}: {exc}")

        try:
            self.save()
        finally:
            self.engine.close()
            self.tray.hide()
