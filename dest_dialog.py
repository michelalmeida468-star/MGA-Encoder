"""Diálogo de configuração de cada estação (transmissão)."""
import os
import copy
import threading
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)

import vstchain
from engine import list_input_devices, list_output_devices
from widgets import WheelComboBox as QComboBox, WheelSpinBox as QSpinBox
from settings import (CUSTOM, PRESETS, PRESET_MAP)
from ui_common import (QCheckBox, _AUDIO_DEVICE_CACHE, _IO_POOL, _PluginJob, _PluginJobSignals, resource, make_icon, validate_dest, WatermarkPage, SERVER_TYPES, SERVER_SHORT, SAMPLERATES, FORMAT_SHORT, FORMATS, BITRATES, _station_vst_configs_equal)  # noqa: F401


class DestDialog(QDialog):
    def __init__(self, cfg, running=False, parent=None, engine=None, on_gain_changed=None, on_source_preview=None):
        super().__init__(parent)
        self.setWindowTitle(f"Estação — {cfg.get('name', 'MGA Encoder 4.0')}")
        self.resize(760, 620)
        self.setMinimumSize(640, 500)
        self._ui_build_started = time.perf_counter()
        self._ui_build_timings = []
        self.cfg = dict(cfg)
        self._initial_cfg = copy.deepcopy(cfg)
        self.engine = engine
        self.on_gain_changed = on_gain_changed
        self.on_source_preview = on_source_preview
        self._previewed_source = False
        self._dialog_closing = False
        self._station_vst_cancel_event = threading.Event()
        self._station_vst_cleanup_pending = False
        self._station_vst_cleanup_started = False
        self._station_vst_ok_button = None
        self._original_gain = float(cfg.get("output_gain_db", 0.0) or 0.0)
        self._gain_changed = False
        self._loading = True
        live_destination = self.engine.dests.get(self.cfg.get("id")) if self.engine else None
        self._station_vst_chain_shared = live_destination is not None
        self._station_vst_original_config = copy.deepcopy(self.cfg.get("station_vst_plugins", []) or [])
        if self._station_vst_chain_shared and live_destination.station_vst is None:
            live_destination.station_vst = vstchain.VstChain()
            live_destination.station_vst.log = live_destination.log
        self.station_vst_chain = live_destination.station_vst if self._station_vst_chain_shared else vstchain.VstChain()
        self.station_vst_chain.log = live_destination.log if self._station_vst_chain_shared else (lambda msg: None)
        if self._station_vst_chain_shared and vstchain.bundled_plugin_path():
            self.cfg["station_vst_initialized"] = True
        # A aparência vem da paleta global ativa; o diálogo não fixa cores próprias.
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 12)
        lay.setSpacing(10)
        heading = QLabel(f"Configurações da estação: {cfg.get('name', 'Nova estação')}")
        heading.setStyleSheet("font-size:18px;font-weight:700;padding:2px 0 6px 0;")
        lay.addWidget(heading)
        if running:
            n = QLabel("Esta estação está no ar. As alterações serão aplicadas ao confirmar; mudanças de servidor ou formato podem reconectar somente esta estação.")
            n.setWordWrap(True)
            n.setObjectName("hint")
            lay.addWidget(n)
        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        tabs.setMovable(False)
        tabs.setUsesScrollButtons(False)
        tabs.tabBar().setExpanding(True)
        tabs.tabBar().setStyleSheet("QTabBar::tab{padding:6px 5px;font-size:9px;min-width:0;} QTabBar::tab:selected{padding-top:9px;}")

        def add_scroll_tab(factory, title):
            started = time.perf_counter()
            widget = factory()
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            widget.setContentsMargins(12, 12, 12, 12)
            scroll.setWidget(widget)
            tabs.addTab(scroll, title)
            self._ui_build_timings.append((title, time.perf_counter() - started))

        add_scroll_tab(self._monitor_tab, "Monitoramento")
        add_scroll_tab(self._server_tab, "Servidor")
        add_scroll_tab(self._quality_tab, "Qualidade")
        add_scroll_tab(self._station_processing_tab, "Processamento")
        add_scroll_tab(self._station_source_tab, "Fonte de áudio")
        add_scroll_tab(self._station_meta_alert_tab, "Metadados")
        self.tabs = tabs
        tabs.currentChanged.connect(self._tab_selection_effect)
        lay.addWidget(tabs, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self._station_vst_ok_button = bb.button(QDialogButtonBox.Ok)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self._cancel)
        lay.addWidget(bb)
        fill_started = time.perf_counter()
        self._fill()
        self._ui_build_timings.append(("Preenchimento", time.perf_counter() - fill_started))
        self._loading = False
        self._update_rows()
        self.monitor_timer = QTimer(self)
        self.monitor_timer.timeout.connect(self._update_monitor)
        self.monitor_timer.start(500)
        # Primeiro deixa o Qt pintar a janela. A leitura do estado da estação
        # ocorre depois, sem bloquear a exibição inicial do diálogo.
        QTimer.singleShot(30, self._update_monitor)
        total = time.perf_counter() - self._ui_build_started
        if total >= 0.5 and parent is not None and hasattr(parent, "_log_line"):
            detail = ", ".join("{} {:.0f} ms".format(name, elapsed * 1000)
                               for name, elapsed in self._ui_build_timings)
            parent._log_line("[Interface] Janela da estação montada em {:.2f} s ({})".format(total, detail))

    def _tab_selection_effect(self, index):
        # O realce da aba selecionada acompanha imediatamente a configuração ativa.
        bar = self.tabs.tabBar()
        bar.setProperty("activeIndex", int(index))
        bar.style().unpolish(bar)
        bar.style().polish(bar)

    def _monitor_tab(self):
        w = QWidget()
        root = QHBoxLayout(w)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(22)
        info = QVBoxLayout()
        self.monitor_state = QLabel("● PARADA")
        self.monitor_state.setStyleSheet("font-size:18px;font-weight:800;color:#8b929c;")
        info.addWidget(self.monitor_state)
        self.monitor_listeners = QLabel("Ouvintes agora: —")
        self.monitor_listeners.setStyleSheet("font-size:17px;font-weight:650;")
        info.addWidget(self.monitor_listeners)
        self.monitor_listener_peak = QLabel("Pico de ouvintes: —")
        info.addWidget(self.monitor_listener_peak)
        self.monitor_peak = QLabel("Pico de saída: L — dBFS · R — dBFS")
        info.addWidget(self.monitor_peak)
        self.monitor_input_peak = QLabel("Pico de entrada: L — dBFS · R — dBFS")
        info.addWidget(self.monitor_input_peak)
        self.monitor_processing = QLabel("Processamento: verificando…")
        self.monitor_processing.setStyleSheet("font-weight:700;padding:7px 9px;border-radius:6px;background:palette(alternate-base);")
        info.addWidget(self.monitor_processing)
        self.monitor_uptime = QLabel("Tempo conectado: —")
        info.addWidget(self.monitor_uptime)
        self.monitor_sent = QLabel("Dados enviados: —")
        info.addWidget(self.monitor_sent)
        self.monitor_health = QLabel("Saúde do áudio: —")
        self.monitor_health.setWordWrap(True)
        info.addWidget(self.monitor_health)
        info.addSpacing(10)
        info.addStretch(1)
        root.addLayout(info, 1)
        root.addStretch(1)
        return w

    def _cancel(self):
        self.reject()

    def reject(self):
        if self._dialog_closing:
            return
        self._dialog_closing = True
        self._station_vst_cancel_event.set()
        self._queue_station_vst_cleanup()
        # Ao cancelar, restaura a fonte anterior ou encerra a pré-escuta da estação ainda não salva.
        if getattr(self, "_previewed_source", False) and self.on_source_preview:
            try:
                self.on_source_preview(copy.deepcopy(self._initial_cfg), True)
            except Exception:
                pass
            self._previewed_source = False
        # Também desfaz o fader se o usuário fechar a janela pelo X.
        if getattr(self, "_gain_changed", False) and self.on_gain_changed:
            self.on_gain_changed(self.cfg.get("id"), self._original_gain, True)
            self._gain_changed = False
        super().reject()

    def _update_monitor(self):
        if not self.engine:
            return
        d = self.engine.dests.get(self.cfg.get("id"))
        if not d:
            self.monitor_state.setText("● SEM FONTE")
            self.monitor_state.setStyleSheet("font-size:18px;font-weight:800;color:#8b929c;")
            self.monitor_listeners.setText("Ouvintes agora: —")
            self.monitor_listener_peak.setText(f"Pico de ouvintes: {int(self.cfg.get('peak', 0) or 0)}")
            self.monitor_peak.setText("Pico de saída: L — dBFS · R — dBFS")
            self.monitor_input_peak.setText("Pico de entrada: L — dBFS · R — dBFS")
            self.monitor_uptime.setText("Tempo conectado: —")
            self.monitor_sent.setText("Dados enviados: —")
            self.monitor_health.setText("Saúde do áudio: aguardando seleção da fonte")
            active = False
        else:
            live = bool(d.connected)
            has_source = bool(getattr(d, "_station_cap", None))
            state = "NO AR" if d.running and live else ("CONECTANDO" if d.running else ("MONITORANDO FONTE" if has_source else "FONTE INDISPONÍVEL"))
            color = "#20a464" if d.running and live else ("#d18a22" if d.running else ("#4388d8" if has_source else "#c34b4b"))
            self.monitor_state.setText(f"● {state}")
            self.monitor_state.setStyleSheet(f"font-size:18px;font-weight:800;color:{color};")
            listeners = str(d.listeners) if d.running and d.listeners is not None else "—"
            self.monitor_listeners.setText(f"Ouvintes agora: {listeners}")
            parent_cfg = next((item for item in getattr(self.parent(), "_dests", lambda: [])()
                               if item.get("id") == self.cfg.get("id")), None)
            peak_listeners = int((parent_cfg or self.cfg).get("peak", 0) or 0)
            if d.listeners is not None:
                peak_listeners = max(peak_listeners, int(d.listeners))
            if d.server_peak is not None:
                peak_listeners = max(peak_listeners, int(d.server_peak))
            self.monitor_listener_peak.setText(f"Pico de ouvintes: {peak_listeners}")
            left, right = d.level_dbfs
            in_left, in_right = d.input_level_dbfs
            self.monitor_peak.setText(f"Pico de saída: L {left:.1f} dBFS · R {right:.1f} dBFS")
            self.monitor_input_peak.setText(f"Pico de entrada: L {in_left:.1f} dBFS · R {in_right:.1f} dBFS")
            elapsed = int(d.connected_seconds())
            self.monitor_uptime.setText(f"Tempo conectado: {elapsed//3600:02d}:{elapsed%3600//60:02d}:{elapsed%60:02d}" if d.running else "Tempo conectado: —")
            self.monitor_sent.setText(f"Dados enviados: {d.bytes_sent / 1048576:.2f} MB" if d.running else "Dados enviados: —")
            self.monitor_health.setText(f"Saúde do áudio: {getattr(d, 'last_audio_health', 'Sem medição')} · Reconexões: {d.reconnects}")
            active = bool(d.processing_active())
        self.monitor_processing.setText("● Processamento ativo" if active else "○ Processamento inativo")
        self.monitor_processing.setStyleSheet(
            "font-weight:700;padding:7px 9px;border-radius:6px;"
            + ("color:#20a464;background:rgba(32,164,100,0.12);" if active else "color:#8b929c;background:palette(alternate-base);")
        )

    def _server_tab(self):
        w = QWidget()
        self.f = f = QFormLayout(w)
        self.e_name = QLineEdit()
        self.chk_auto = QCheckBox("Incluir em “Iniciar todas” e no início automático por sinal")
        self.cb_type = QComboBox()
        for t, d in SERVER_TYPES:
            self.cb_type.addItem(t, d)
        self.cb_type.currentIndexChanged.connect(self._update_rows)
        self.e_host = QLineEdit()
        self.sp_port = QSpinBox()
        self.sp_port.setRange(1, 65534)
        self.chk_tls = QCheckBox("Conexão segura (TLS/HTTPS) — só Icecast; use a porta TLS do servidor")
        self.chk_tls.setToolTip("Criptografa a senha e o áudio. O servidor precisa ter TLS ativo nessa porta "
                                "(muitos provedores usam 443 ou 8443). O certificado é verificado.")
        self.chk_auto_reconnect = QCheckBox("Reconectar automaticamente quando a conexão cair")
        self.sp_reconnect_seconds = QSpinBox()
        self.sp_reconnect_seconds.setRange(1, 120)
        self.sp_reconnect_seconds.setSuffix(" segundos")
        self.chk_auto_reconnect.toggled.connect(self.sp_reconnect_seconds.setEnabled)
        self.sp_max_listeners = QSpinBox()
        self.sp_max_listeners.setRange(1, 10000)
        self.sp_max_listeners.setValue(100)
        self.lb_hint = QLabel("Porta de escuta do servidor. O encoder usa automaticamente porta + 1.")
        self.lb_hint.setObjectName("hint")
        self.e_user = QLineEdit()
        self.e_pass = QLineEdit()
        self.e_pass.setEchoMode(QLineEdit.Password)
        self.e_mount = QLineEdit()
        self.sp_sid = QSpinBox()
        self.sp_sid.setRange(1, 99)
        self.e_admin = QLineEdit()
        self.e_admin.setEchoMode(QLineEdit.Password)
        self.e_admin.setPlaceholderText("opcional – só para enviar o título da música")
        self.e_sname, self.e_genre, self.e_desc, self.e_url = QLineEdit(), QLineEdit(), QLineEdit(), QLineEdit()
        self.chk_public = QCheckBox("Listar em diretórios públicos")
        rows = [("Nome da transmissão", self.e_name), (None, self.chk_auto), ("Tipo de servidor", self.cb_type),
                ("Endereço (host)", self.e_host), ("Porta", self.sp_port), (None, self.chk_tls), (None, self.lb_hint),
                (None, self.chk_auto_reconnect), ("Intervalo de reconexão", self.sp_reconnect_seconds),
                ("Máximo de ouvintes", self.sp_max_listeners),
                ("Usuário", self.e_user), ("Senha da fonte", self.e_pass), ("Ponto de transmissão", self.e_mount),
                ("Stream ID (SID)", self.sp_sid), ("Senha de admin", self.e_admin),
                ("Nome da rádio", self.e_sname), ("Gênero", self.e_genre), ("Descrição", self.e_desc),
                ("Site", self.e_url), (None, self.chk_public)]
        for label, wd in rows:
            f.addRow(label, wd) if label else f.addRow(wd)
        return w

    def _station_processing_tab(self):
        w = QWidget()
        f = QFormLayout(w)
        # Processamento da estação feito exclusivamente pelos plugins VST.
        self.station_vst_list = QListWidget()
        self.station_vst_list.setMinimumHeight(130)
        self.station_vst_list.itemChanged.connect(self._station_vst_toggled)
        vst_buttons = QHBoxLayout()
        self.btn_station_vst2 = QPushButton("Adicionar DLL VST2")
        self.btn_station_vst3 = QPushButton("Adicionar pasta")
        self.btn_station_vst_scan = QPushButton("Buscar instalados")
        self.btn_station_vst_remove = QPushButton("Remover")
        self.btn_station_vst_bypass = QPushButton("Ativar bypass")
        self.btn_station_vst_bypass.setToolTip("Desvia o áudio do plugin selecionado sem removê-lo nem perder seus ajustes.")
        for button in (self.btn_station_vst2, self.btn_station_vst3, self.btn_station_vst_scan, self.btn_station_vst_remove, self.btn_station_vst_bypass):
            vst_buttons.addWidget(button)
        self.btn_station_vst2.clicked.connect(self._station_vst_add_dll)
        self.btn_station_vst3.clicked.connect(self._station_vst_add_vst3)
        self.btn_station_vst_scan.clicked.connect(self._station_vst_scan_installed)
        self.btn_station_vst_remove.clicked.connect(self._station_vst_remove)
        self.btn_station_vst_bypass.clicked.connect(self._station_vst_bypass)
        self.station_vst_list.itemDoubleClicked.connect(self._station_vst_item_double_clicked)
        self.station_vst_list.currentRowChanged.connect(self._station_vst_update_bypass_button)
        self.chk_auto_loudness = QCheckBox("Nivelar o volume automaticamente para o alvo de loudness (Configurações > Opções)")
        self.chk_auto_loudness.setToolTip(
            "Mede o LUFS da saída desta estação e ajusta o ganho aos poucos (até ±12 dB) para mantê-lo no alvo, "
            "com ou sem plugins. Em silêncio ou pausa o ajuste congela. O fader de nível continua valendo como ajuste "
            "fino por cima do alvo, e o limitador protege os picos.")
        f.addRow(self.chk_auto_loudness)
        f.addRow("Plugins desta estação:", self.station_vst_list)
        f.addRow(vst_buttons)
        self.lb_station_vst_status = QLabel("")
        self.lb_station_vst_status.setObjectName("hint")
        f.addRow(self.lb_station_vst_status)
        vst_note = QLabel("Dê duplo clique em um plugin para abrir sua janela de configuração. Ela permanece aberta mesmo quando você fecha as configurações da estação; feche-a pela própria janela do plugin. Use o bypass para desviar o áudio sem remover o plugin.")
        vst_note.setWordWrap(True); vst_note.setObjectName("hint")
        f.addRow(vst_note)
        return w

    def _station_vst_refresh(self, select=None):
        self.station_vst_list.blockSignals(True)
        self.station_vst_list.clear()
        for entry in self.station_vst_chain.items:
            kind = "[{}] ".format(entry.get("kind")) if entry.get("kind") else ""
            suffix = " — ERRO: " + str(entry["error"]) if entry.get("error") else ""
            item = QListWidgetItem(kind + entry.get("name", os.path.basename(entry.get("path", ""))) + suffix)
            item.setToolTip(entry.get("path", ""))
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if entry.get("enabled", True) else Qt.Unchecked)
            self.station_vst_list.addItem(item)
        if select is not None and 0 <= select < self.station_vst_list.count():
            self.station_vst_list.setCurrentRow(select)
        self.station_vst_list.blockSignals(False)
        self._station_vst_update_bypass_button()

    def _station_vst_update_bypass_button(self, *_):
        row = self.station_vst_list.currentRow()
        valid = 0 <= row < len(self.station_vst_chain.items)
        self.btn_station_vst_bypass.setEnabled(valid and not getattr(self, "_station_vst_busy", False))
        if not valid:
            self.btn_station_vst_bypass.setText("Ativar bypass")
            return
        entry = self.station_vst_chain.items[row]
        self.btn_station_vst_bypass.setText(
            "Desativar bypass" if not entry.get("enabled", True) else "Ativar bypass"
        )

    def _station_vst_bypass(self):
        row = self.station_vst_list.currentRow()
        if not 0 <= row < len(self.station_vst_chain.items):
            return
        entry = self.station_vst_chain.items[row]
        self.station_vst_chain.set_enabled(row, not bool(entry.get("enabled", True)))
        self._station_vst_refresh(select=row)

    def _run_station_vst_job(self, operation, description):
        if getattr(self, "_station_vst_busy", False):
            return
        self._station_vst_busy = True
        self.lb_station_vst_status.setText("Aguarde: " + description)
        buttons = (self.btn_station_vst2, self.btn_station_vst3, self.btn_station_vst_scan, self.btn_station_vst_remove, self.btn_station_vst_bypass)
        for button in buttons:
            button.setEnabled(False)
        if self._station_vst_ok_button is not None:
            self._station_vst_ok_button.setEnabled(False)
        self._station_vst_cancel_event.clear()
        job = _PluginJob(operation)
        job.signals.finished.connect(self._station_vst_job_finished)
        self._station_vst_job = job
        _IO_POOL.start(job)

    def _load_initial_station_vst(self):
        if self._dialog_closing:
            return
        entries = list(getattr(self, "_pending_station_vst_entries", []) or [])
        self._pending_station_vst_entries = []
        if not entries:
            return
        def load_all():
            errors = []
            for entry in entries:
                if self._station_vst_cancel_event.is_set():
                    break
                path = entry.get("path", "")
                if not path:
                    continue
                try:
                    self.station_vst_chain.add(path, bool(entry.get("enabled", True)), entry.get("state"))
                except Exception as exc:
                    self.station_vst_chain.add_failed(entry, str(exc))
                    errors.append("{}: {}".format(path, exc))
            return errors
        self._run_station_vst_job(load_all, "carregando plugins salvos")

    def _station_vst_job_finished(self, result, error):
        # Um trabalho pode terminar depois que o usuário fechou o diálogo.
        # Não tocar em widgets de uma janela que já está sendo destruída.
        self._station_vst_busy = False
        if self._dialog_closing:
            self._station_vst_cleanup_pending = False
            self._queue_station_vst_cleanup()
            return
        if self._station_vst_ok_button is not None:
            self._station_vst_ok_button.setEnabled(True)
        for button in (self.btn_station_vst2, self.btn_station_vst3, self.btn_station_vst_scan, self.btn_station_vst_remove):
            button.setEnabled(True)
        self._station_vst_update_bypass_button()
        self.lb_station_vst_status.setText("")
        self._station_vst_refresh()
        if error is not None:
            QMessageBox.warning(self, "Plugins da estação", str(error))
        elif isinstance(result, dict) and "plugin_scan" in result:
            found, info = result["plugin_scan"]
            self._station_vst_choose_found(found, info, result.get("title", "Plugins encontrados"),
                                           result.get("only_vst3", False))
        elif isinstance(result, list) and result:
            QMessageBox.warning(self, "Plugins da estação", "Alguns plugins não puderam ser carregados: " + " | ".join(result))
        pending = getattr(self, "_station_vst_pending_editor", None)
        self._station_vst_pending_editor = None
        if pending is not None and error is None and pending < len(self.station_vst_chain.items):
            self.station_vst_list.setCurrentRow(pending)
            self._station_vst_editor()

    def _station_vst_add_paths(self, paths):
        paths = list(paths)
        def load_all():
            errors = []
            for path in paths:
                if self._station_vst_cancel_event.is_set():
                    break
                if any(x.get("path", "").lower() == path.lower() for x in self.station_vst_chain.items):
                    continue
                try:
                    self.station_vst_chain.add(path)
                except Exception as exc:
                    errors.append("{}: {}".format(path, exc))
            return errors
        self._run_station_vst_job(load_all, "carregando plugins")

    def _station_vst_add_dll(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Selecionar plugins VST2", "", "Plugins VST2 (*.dll)")
        self._station_vst_add_paths(paths)

    def _station_vst_add_vst3(self):
        folder = QFileDialog.getExistingDirectory(self, "Selecione a pasta que contém o plugin VST3")
        if not folder:
            return
        if folder.lower().endswith(".vst3"):
            self._station_vst_add_paths([folder])
            return
        # A varredura recursiva pode levar vários segundos; nunca executá-la
        # na thread gráfica, para a janela não ficar branca ou sem responder.
        self._run_station_vst_job(
            lambda: {"plugin_scan": vstchain.scan_folder(folder), "title": "Plugins encontrados na pasta"},
            "procurando plugins na pasta")

    def _station_vst_scan_installed(self):
        extra = list(getattr(self.parent(), "cfg", {}).get("plugin_folders", []) if self.parent() else [])
        self._run_station_vst_job(
            lambda: {"plugin_scan": vstchain.scan_installed(extra), "title": "Plugins instalados"},
            "buscando plugins instalados")

    def _station_vst_choose_found(self, found, info, title, only_vst3=False):
        found = [(path, kind) for path, kind in found if not only_vst3 or kind == "VST3"]
        if not found:
            QMessageBox.information(self, title, "Nenhum plugin compatível foi encontrado nas pastas verificadas.")
            return
        dialog = QDialog(self); dialog.setWindowTitle(title); dialog.resize(650, 420)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("{} plugin(s) encontrados. Selecione os que deseja adicionar.".format(len(found))))
        listing = QListWidget(); listing.setSelectionMode(QListWidget.ExtendedSelection)
        for path, kind in found:
            item = QListWidgetItem("[{}] {}".format(kind, os.path.basename(path)))
            item.setData(Qt.UserRole, path); item.setToolTip(path); listing.addItem(item)
        layout.addWidget(listing)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept); buttons.rejected.connect(dialog.reject); layout.addWidget(buttons)
        if dialog.exec():
            self._station_vst_add_paths([item.data(Qt.UserRole) for item in listing.selectedItems()])

    def _station_vst_toggled(self, item):
        self.station_vst_chain.set_enabled(self.station_vst_list.row(item), item.checkState() == Qt.Checked)
        self._station_vst_update_bypass_button()

    def _station_vst_remove(self):
        row = self.station_vst_list.currentRow()
        if row < 0:
            return
        # A remoção depende de IPC com o processo do plugin; mantém a UI livre.
        # A remoção pode depender de IPC com o processo do plugin. Executa fora
        # da thread gráfica e só atualiza a lista após confirmação do host.
        self._run_station_vst_job(
            lambda: self.station_vst_chain.remove(row),
            "removendo plugin")

    def _station_vst_item_double_clicked(self, *_):
        self._station_vst_editor()

    def _station_vst_editor(self):
        row = self.station_vst_list.currentRow()
        if row < 0:
            return
        if row >= len(self.station_vst_chain.items):
            return
        entry = self.station_vst_chain.items[row]
        if not entry.get("has_editor", False):
            QMessageBox.information(self, "Plugin", "Este plugin não disponibiliza uma janela de configuração.")
            return
        if getattr(self, "_station_vst_busy", False):
            # Antes o duplo clique era ignorado em silêncio durante o carregamento dos plugins salvos.
            self._station_vst_pending_editor = row
            self.lb_station_vst_status.setText("Aguarde: a janela do plugin abrirá assim que o carregamento terminar")
            return
        self._run_station_vst_job(lambda: self.station_vst_chain.show_editor(row), "abrindo a janela do plugin")

    def _queue_station_vst_cleanup(self):
        if getattr(self, "_station_vst_cleanup_started", False):
            return
        self._station_vst_cleanup_started = True
        shared = self._station_vst_chain_shared
        chain = self.station_vst_chain
        if shared:
            # A cadeia compartilhada pertence ao motor da estação, não à janela.
            # Fechar/cancelar o diálogo nunca pode descarregar os plugins ativos:
            # isso interrompia o processamento e fechava os editores junto com o host.
            # Alterações na cadeia compartilhada são aplicadas em tempo real e
            # permanecem ativas; a próxima confirmação da estação grava sua configuração.
            self._station_vst_cleanup_pending = False
            return
        if chain is not None:
            # Cadeia temporária de uma estação ainda não criada: só ela pertence
            # ao diálogo e pode ser encerrada quando a janela é descartada.
            _IO_POOL.start(_PluginJob(chain.close))

    def _close_station_vst_editor_chain(self):
        self._queue_station_vst_cleanup()

    def _restore_station_vst_chain(self):
        self._queue_station_vst_cleanup()

    def _station_source_tab(self):
        w = QWidget()
        f = QFormLayout(w)
        self.cb_audio_source = QComboBox()
        self.cb_audio_source.addItem("Entrada de áudio", "input")
        self.cb_audio_source.addItem("Alto-falante / saída do computador", "output")
        self.cb_audio_input = QComboBox()
        self.cb_audio_output = QComboBox()
        # Reutiliza a enumeração já feita na inicialização: abrir a janela de
        # configuração não deve bloquear a interface consultando drivers de áudio.
        input_devices = _AUDIO_DEVICE_CACHE["input"] or []
        output_devices = _AUDIO_DEVICE_CACHE["output"] or []
        self._station_devices_need_scan = (_AUDIO_DEVICE_CACHE["input"] is None
                                           or _AUDIO_DEVICE_CACHE["output"] is None)
        for label, idx in input_devices:
            self.cb_audio_input.addItem(label, label)
        for label, idx in output_devices:
            self.cb_audio_output.addItem(label, label)
        self.lb_source_note = QLabel(
            "Escolha uma entrada física (microfone, mesa ou linha) ou a saída do computador "
            "(alto-falantes/fones). Ao selecionar o dispositivo, a captura e a modulação desta estação começam imediatamente, "
            "mesmo antes de colocar a transmissão no ar. Cada estação mantém sua própria fonte."
        )
        self.lb_source_note.setWordWrap(True)
        self.lb_source_note.setObjectName("hint")
        self.cb_audio_source.currentIndexChanged.connect(self._source_rows)
        self.cb_audio_input.currentIndexChanged.connect(self._schedule_source_preview)
        self.cb_audio_output.currentIndexChanged.connect(self._schedule_source_preview)
        f.addRow("Tipo de fonte:", self.cb_audio_source)
        f.addRow("Entrada disponível:", self.cb_audio_input)
        f.addRow("Alto-falante / saída:", self.cb_audio_output)
        f.addRow(self.lb_source_note)
        self._source_rows()
        if self._station_devices_need_scan:
            QTimer.singleShot(0, self._load_station_devices_async)
        return w

    def _load_station_devices_async(self):
        if self._dialog_closing or getattr(self, "_station_devices_job", None) is not None:
            return
        def scan():
            inputs = (_AUDIO_DEVICE_CACHE["input"] if _AUDIO_DEVICE_CACHE["input"] is not None
                      else list_input_devices())
            outputs = (_AUDIO_DEVICE_CACHE["output"] if _AUDIO_DEVICE_CACHE["output"] is not None
                       else list_output_devices())
            return inputs, outputs
        job = _PluginJob(scan)
        job.signals.finished.connect(self._station_devices_loaded)
        self._station_devices_job = job
        _IO_POOL.start(job)

    def _station_devices_loaded(self, result, error):
        self._station_devices_job = None
        if self._dialog_closing:
            return
        if error is not None:
            self.lb_source_note.setText("Não foi possível consultar os dispositivos de áudio: " + str(error))
            return
        inputs, outputs = result
        _AUDIO_DEVICE_CACHE["input"] = inputs
        _AUDIO_DEVICE_CACHE["output"] = outputs
        for combo, devices in ((self.cb_audio_input, inputs), (self.cb_audio_output, outputs)):
            selected = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            for label, idx in devices:
                combo.addItem(label, label)
            index = combo.findData(selected)
            if index >= 0:
                combo.setCurrentIndex(index)
            combo.blockSignals(False)
        mode = self.cb_audio_source.currentData()
        self.cb_audio_input.setEnabled(mode == "input")
        self.cb_audio_output.setEnabled(mode == "output")

    def _source_rows(self, *_):
        if not hasattr(self, "cb_audio_source"):
            return
        mode = self.cb_audio_source.currentData()
        self.cb_audio_input.setEnabled(mode == "input")
        self.cb_audio_output.setEnabled(mode == "output")
        self._schedule_source_preview()

    def _schedule_source_preview(self, *_):
        if self._loading or self._dialog_closing or not self.on_source_preview:
            return
        QTimer.singleShot(180, self._preview_source_now)

    def _preview_source_now(self):
        if self._loading or self._dialog_closing or not self.on_source_preview:
            return
        cfg = self.result_cfg()
        selected = cfg.get("audio_input_device") if cfg.get("audio_source_mode") == "input" else cfg.get("audio_output_device")
        if not selected:
            return
        try:
            message = self.on_source_preview(cfg, False)
            self._previewed_source = True
            self.lb_source_note.setText("● " + str(message or "Fonte individual ativa; modulação em andamento."))
            self.lb_source_note.setStyleSheet("color:#20a464;font-weight:700;padding:6px;")
        except Exception as exc:
            self.lb_source_note.setText("Não foi possível iniciar a fonte: " + str(exc))
            self.lb_source_note.setStyleSheet("color:#d34b4b;font-weight:700;padding:6px;")

    def _station_meta_alert_tab(self):
        w = QWidget()
        f = QFormLayout(w)
        self.cb_station_meta_mode = QComboBox()
        self.cb_station_meta_mode.addItem("Texto digitado manualmente", "manual")
        self.cb_station_meta_mode.addItem("Arquivo TXT / XML / JSON (detecção automática)", "file")
        self.cb_station_meta_mode.addItem("Endereço URL (TXT / XML / JSON)", "url")
        self.e_station_title = QLineEdit()
        self.e_station_title.setPlaceholderText("Artista - Música ou texto que será enviado para esta estação")
        self.e_station_meta_source = QLineEdit()
        self.e_station_meta_source.setPlaceholderText("Caminho do arquivo .txt, .xml, .json ou endereço URL")
        self.btn_station_meta_browse = QPushButton("Procurar…")
        self.btn_station_meta_browse.clicked.connect(self._browse_station_metadata)
        meta_source_row = QWidget()
        meta_source_layout = QHBoxLayout(meta_source_row)
        meta_source_layout.setContentsMargins(0, 0, 0, 0)
        meta_source_layout.addWidget(self.e_station_meta_source, 1)
        meta_source_layout.addWidget(self.btn_station_meta_browse)
        self._meta_source_row = meta_source_row
        self.sp_station_meta_interval = QSpinBox(); self.sp_station_meta_interval.setRange(2, 3600); self.sp_station_meta_interval.setSuffix(" s")
        self.sp_station_alert_grace = QSpinBox(); self.sp_station_alert_grace.setRange(5, 3600); self.sp_station_alert_grace.setSuffix(" s")
        self.sp_station_alert_repeat = QSpinBox(); self.sp_station_alert_repeat.setRange(0, 1440); self.sp_station_alert_repeat.setSuffix(" min")
        self.sp_station_alert_silence = QSpinBox(); self.sp_station_alert_silence.setRange(0, 1440); self.sp_station_alert_silence.setSuffix(" min")
        self.chk_station_alerts = QCheckBox("Ativar alertas para esta estação")
        self.chk_station_alerts.setTristate(True)
        self.chk_station_alerts.setToolTip("Indeterminado = herdar a configuração global; marcado = ativar; desmarcado = desativar.")
        self.chk_station_recovery = QCheckBox("Avisar quando esta estação voltar ao ar")
        self.chk_station_tray = QCheckBox("Notificação do Windows")
        self.chk_station_email = QCheckBox("Enviar por e-mail")
        self.e_station_smtp_host = QLineEdit(); self.e_station_smtp_host.setPlaceholderText("smtp.gmail.com")
        self.sp_station_smtp_port = QSpinBox(); self.sp_station_smtp_port.setRange(1, 65535); self.sp_station_smtp_port.setValue(465)
        self.cb_station_smtp_sec = QComboBox()
        for label, value in (("SSL", "ssl"), ("STARTTLS", "starttls"), ("Sem criptografia", "none")): self.cb_station_smtp_sec.addItem(label, value)
        self.e_station_smtp_user = QLineEdit()
        self.e_station_smtp_pass = QLineEdit(); self.e_station_smtp_pass.setEchoMode(QLineEdit.Password)
        self.e_station_mail_from = QLineEdit()
        self.e_station_mail_to = QLineEdit(); self.e_station_mail_to.setPlaceholderText("destino@exemplo.com")
        self.chk_station_tg = QCheckBox("Enviar por Telegram")
        self.e_station_tg_token = QLineEdit(); self.e_station_tg_token.setEchoMode(QLineEdit.Password)
        self.e_station_tg_chat = QLineEdit()
        f.addRow("Fonte de metadados:", self.cb_station_meta_mode)
        f.addRow("Texto manual:", self.e_station_title)
        f.addRow("Arquivo TXT / XML / JSON ou URL:", self._meta_source_row)
        f.addRow("Intervalo de leitura:", self.sp_station_meta_interval)
        f.addRow("Alertas:", self.chk_station_alerts)
        f.addRow("Aguardar queda:", self.sp_station_alert_grace)
        f.addRow("Repetir aviso:", self.sp_station_alert_repeat)
        f.addRow("Avisar silêncio após:", self.sp_station_alert_silence)
        f.addRow(self.chk_station_recovery)
        f.addRow(QLabel("Canais e credenciais exclusivos desta estação"))
        f.addRow(self.chk_station_tray); f.addRow(self.chk_station_email)
        f.addRow("Servidor SMTP:", self.e_station_smtp_host); f.addRow("Porta SMTP:", self.sp_station_smtp_port)
        f.addRow("Segurança SMTP:", self.cb_station_smtp_sec); f.addRow("Usuário SMTP:", self.e_station_smtp_user)
        f.addRow("Senha SMTP:", self.e_station_smtp_pass); f.addRow("Remetente:", self.e_station_mail_from)
        f.addRow("Destinatário(s):", self.e_station_mail_to); f.addRow(self.chk_station_tg)
        f.addRow("Token do bot:", self.e_station_tg_token); f.addRow("ID do chat:", self.e_station_tg_chat)
        note = QLabel("Cada estação pode usar notificações próprias. No Windows, as credenciais são protegidas por DPAPI.")
        note.setWordWrap(True); note.setObjectName("hint")
        f.addRow(note)
        self._meta_form = f
        self.cb_station_meta_mode.currentIndexChanged.connect(self._update_station_meta_rows)
        self._update_station_meta_rows()
        return w

    def _browse_station_metadata(self):
        path, _ = QFileDialog.getOpenFileName(self, "Selecionar fonte de metadados", "",
                                               "Metadados (*.txt *.xml *.json *.csv *.log);;Todos os arquivos (*.*)")
        if path:
            self.e_station_meta_source.setText(path)

    def _update_station_meta_rows(self, *_):
        mode = self.cb_station_meta_mode.currentData()
        manual = mode == "manual"
        source = mode in ("file", "xml_file", "url")
        self._meta_form.setRowVisible(self.e_station_title, manual)
        self._meta_form.setRowVisible(self._meta_source_row, source)
        self._meta_form.setRowVisible(self.sp_station_meta_interval, source)
        self.btn_station_meta_browse.setVisible(mode == "file")
        self.sp_station_meta_interval.setEnabled(source)

    def _quality_tab(self):
        w = QWidget()
        f = QFormLayout(w)
        self.cb_preset = QComboBox()
        for name, _ in PRESETS:
            self.cb_preset.addItem(name)
        self.cb_preset.addItem(CUSTOM)
        self.cb_preset.currentTextChanged.connect(self._preset_changed)
        self.cb_format = QComboBox()
        for t, d in FORMATS:
            self.cb_format.addItem(t, d)
        self.cb_bitrate = QComboBox()
        for b in BITRATES:
            self.cb_bitrate.addItem(f"{b} kbps", b)
        self.cb_sr = QComboBox()
        for s in SAMPLERATES:
            self.cb_sr.addItem(f"{s} Hz", s)
        self.cb_ch = QComboBox()
        self.cb_ch.addItem("Mono", 1)
        self.cb_ch.addItem("Estéreo", 2)
        for c in (self.cb_format, self.cb_bitrate, self.cb_sr, self.cb_ch):
            c.activated.connect(self._manual)
        self.cb_format.activated.connect(self._format_compat)
        self.cb_sr.activated.connect(self._format_compat)
        f.addRow("Predefinição de qualidade", self.cb_preset)
        f.addRow("Formato", self.cb_format)
        f.addRow("Taxa de bits", self.cb_bitrate)
        f.addRow("Taxa de amostragem", self.cb_sr)
        f.addRow("Canais", self.cb_ch)
        note = QLabel("Shoutcast aceita apenas MP3 e AAC. Opus usa sempre 48 kHz para melhor resultado. "
                      "Cada transmissão pode ter a sua própria qualidade.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        f.addRow(note)
        return w

    def _update_rows(self, *_):
        t = self.cb_type.currentData()
        icecast_family = t in ("icecast", "radioboss_cloud")
        internal = t == "internal"
        self.f.setRowVisible(self.e_user, icecast_family)
        self.f.setRowVisible(self.chk_tls, icecast_family)
        self.f.setRowVisible(self.e_pass, not internal)
        self.f.setRowVisible(self.e_mount, icecast_family or internal)
        self.f.setRowVisible(self.lb_hint, not icecast_family)
        self.f.setRowVisible(self.sp_sid, t == "shoutcast2")
        self.f.setRowVisible(self.e_admin, t == "shoutcast2")
        self.f.setRowVisible(self.sp_max_listeners, internal)
        if internal:
            self.lb_hint.setText("O MGA abrirá um endereço de áudio no próprio computador. Para ouvintes externos, libere a porta no roteador e no firewall.")
            self.e_host.setPlaceholderText("Endereço para os ouvintes (ex.: 192.168.1.20)")
        elif t == "radioboss_cloud":
            self.lb_hint.setText("Use o endereço, a porta, o usuário, a senha e o ponto de transmissão informados no painel do RadioBOSS Cloud. A conexão utiliza Icecast.")
            self.e_host.setPlaceholderText("Endereço fornecido pelo RadioBOSS Cloud")
        else:
            self.lb_hint.setText("Porta de escuta do servidor. O Shoutcast recebe a conexão de envio automaticamente na porta + 1.")
            self.e_host.setPlaceholderText("Endereço do servidor")

    def _preset_changed(self, name):
        p = PRESET_MAP.get(name)
        if not p or self._loading:
            return
        self.cb_format.setCurrentIndex(self.cb_format.findData(p["format"]))
        self.cb_bitrate.setCurrentIndex(self.cb_bitrate.findData(p["bitrate"]))
        self.cb_sr.setCurrentIndex(self.cb_sr.findData(p["samplerate"]))
        self.cb_ch.setCurrentIndex(self.cb_ch.findData(p["channels"]))

    def _format_compat(self, *_):
        fmt = self.cb_format.currentData()
        if fmt == "opus":
            idx = self.cb_sr.findData(48000)
            if idx >= 0:
                self.cb_sr.setCurrentIndex(idx)

    def _manual(self, *_):
        if not self._loading:
            self.cb_preset.setCurrentText(CUSTOM)

    def _fill(self):
        c = self.cfg
        self.e_name.setText(c["name"])
        self.chk_auto.setChecked(bool(c["auto_start"]))
        self.cb_type.setCurrentIndex(max(0, self.cb_type.findData(c["server_type"])))
        self.e_host.setText(c["host"])
        self.sp_port.setValue(int(c["port"]))
        self.chk_tls.setChecked(bool(c.get("tls", False)))
        self.chk_auto_loudness.setChecked(bool(c.get("auto_loudness", False)))
        self.chk_auto_reconnect.setChecked(bool(c.get("auto_reconnect", True)))
        self.sp_reconnect_seconds.setValue(max(1, min(120, int(c.get("reconnect_interval", 5) or 5))))
        self.sp_reconnect_seconds.setEnabled(self.chk_auto_reconnect.isChecked())
        self.sp_max_listeners.setValue(max(1, min(10000, int(c.get("max_listeners", 100) or 100))))
        self.e_user.setText(c["username"])
        self.e_pass.setText(c["password"])
        self.e_mount.setText(c["mount"])
        self.sp_sid.setValue(int(c["sid"]))
        self.e_admin.setText(c["admin_password"])
        self.e_sname.setText(c["station_name"])
        self.e_genre.setText(c["genre"])
        self.e_desc.setText(c["description"])
        self.e_url.setText(c["url"])
        self.chk_public.setChecked(bool(c["public"]))
        i = self.cb_preset.findText(c["preset"])
        self.cb_preset.setCurrentIndex(i if i >= 0 else self.cb_preset.count() - 1)
        self.cb_format.setCurrentIndex(max(0, self.cb_format.findData(c["format"])))
        self.cb_bitrate.setCurrentIndex(max(0, self.cb_bitrate.findData(int(c["bitrate"]))))
        self.cb_sr.setCurrentIndex(max(0, self.cb_sr.findData(int(c["samplerate"]))))
        self.cb_ch.setCurrentIndex(max(0, self.cb_ch.findData(int(c["channels"]))))
        source_mode = c.get("audio_source_mode", "input")
        if source_mode == "shared":
            source_mode = "input"
        self.cb_audio_source.setCurrentIndex(max(0, self.cb_audio_source.findData(source_mode)))
        self.cb_audio_input.setCurrentIndex(max(0, self.cb_audio_input.findData(c.get("audio_input_device", ""))))
        self.cb_audio_output.setCurrentIndex(max(0, self.cb_audio_output.findData(c.get("audio_output_device", ""))))
        self._source_rows()
        self.cb_station_meta_mode.setCurrentIndex(max(0, self.cb_station_meta_mode.findData(c.get("station_meta_mode", "inherit"))))
        self.e_station_title.setText(c.get("station_meta_text", c.get("station_meta_manual", "")))
        self.e_station_meta_source.setText(c.get("station_meta_file", "") if c.get("station_meta_mode") in ("file", "xml_file") else c.get("station_meta_url", ""))
        self.sp_station_meta_interval.setValue(int(c.get("station_meta_interval", 5) or 5))
        self.sp_station_alert_grace.setValue(int(c.get("station_alert_grace_s", 30) or 30))
        self.sp_station_alert_repeat.setValue(int(c.get("station_alert_repeat_min", 30) or 0))
        self.sp_station_alert_silence.setValue(int(c.get("station_alert_silence_min", 0) or 0))
        alert_override = c.get("station_alerts_enabled", None)
        self.chk_station_alerts.setCheckState(Qt.PartiallyChecked if alert_override is None else (Qt.Checked if alert_override else Qt.Unchecked))
        self.chk_station_recovery.setChecked(bool(c.get("station_alert_recovered", True)))
        self.chk_station_tray.setChecked(bool(c.get("station_alert_tray", True)))
        self.chk_station_email.setChecked(bool(c.get("station_alert_email", False)))
        self.e_station_smtp_host.setText(c.get("station_smtp_host", ""))
        self.sp_station_smtp_port.setValue(int(c.get("station_smtp_port", 465) or 465))
        self.cb_station_smtp_sec.setCurrentIndex(max(0, self.cb_station_smtp_sec.findData(c.get("station_smtp_security", "ssl"))))
        self.e_station_smtp_user.setText(c.get("station_smtp_user", "")); self.e_station_smtp_pass.setText(c.get("station_smtp_pass", ""))
        self.e_station_mail_from.setText(c.get("station_mail_from", "")); self.e_station_mail_to.setText(c.get("station_mail_to", ""))
        self.chk_station_tg.setChecked(bool(c.get("station_alert_tg", False)))
        self.e_station_tg_token.setText(c.get("station_tg_token", "")); self.e_station_tg_chat.setText(c.get("station_tg_chat", ""))
        if not self._station_vst_chain_shared:
            # Não carrega DLLs VST dentro do construtor da janela: alguns plugins
            # demoram para inicializar e deixavam o diálogo branco/bloqueado.
            self._pending_station_vst_entries = list(c.get("station_vst_plugins", []) or [])
            # Em uma estação ainda não configurada, inclui automaticamente o VST
            # distribuído com o MGA Encoder. A marca evita reinstalá-lo caso o
            # operador escolha removê-lo manualmente e confirme a configuração.
            if not self._pending_station_vst_entries and not c.get("station_vst_initialized", False):
                bundled = vstchain.bundled_plugin_path()
                if bundled:
                    self._pending_station_vst_entries = [{"path": bundled, "enabled": True}]
                    self.cfg["station_vst_initialized"] = True
            if self._pending_station_vst_entries:
                QTimer.singleShot(0, self._load_initial_station_vst)
        self._station_vst_refresh()
        self._format_compat()

    def result_cfg(self):
        c = dict(self.cfg)
        c.update(name=self.e_name.text().strip() or "Transmissão", auto_start=self.chk_auto.isChecked(),
                 server_type=self.cb_type.currentData(), host=self.e_host.text().strip(), port=self.sp_port.value(),
                 auto_loudness=self.chk_auto_loudness.isChecked(),
                 tls=self.chk_tls.isChecked() and self.cb_type.currentData() in ("icecast", "radioboss_cloud"),
                 bind_host="0.0.0.0", max_listeners=self.sp_max_listeners.value(),
                 auto_reconnect=self.chk_auto_reconnect.isChecked(), reconnect_interval=self.sp_reconnect_seconds.value(),
                 username=self.e_user.text().strip() or "source", password=self.e_pass.text(),
                 mount=self.e_mount.text().strip() or "/stream", sid=self.sp_sid.value(),
                 admin_password=self.e_admin.text(), station_name=self.e_sname.text(), genre=self.e_genre.text(),
                 description=self.e_desc.text(), url=self.e_url.text(), public=self.chk_public.isChecked(),
                 preset=self.cb_preset.currentText(), format=self.cb_format.currentData(),
                 bitrate=self.cb_bitrate.currentData(), samplerate=self.cb_sr.currentData(),
                 channels=self.cb_ch.currentData(),
                 output_gain_db=float(self.cfg.get("output_gain_db", 0.0) or 0.0),
                 station_vst_plugins=self.station_vst_chain.to_config(refresh=False),
                 audio_source_mode=self.cb_audio_source.currentData(),
                 audio_input_device=self.cb_audio_input.currentData() or "",
                 audio_output_device=self.cb_audio_output.currentData() or "",
                 station_meta_text=(self.e_station_title.text().strip() if self.cb_station_meta_mode.currentData() == "manual" else ""),
                 station_meta_mode=self.cb_station_meta_mode.currentData(),
                 station_meta_manual=self.e_station_title.text().strip(),
                 station_meta_file=(self.e_station_meta_source.text().strip() if self.cb_station_meta_mode.currentData() == "file" else ""),
                 station_meta_format="auto",
                 station_meta_url=(self.e_station_meta_source.text().strip() if self.cb_station_meta_mode.currentData() == "url" else ""),
                 station_meta_interval=self.sp_station_meta_interval.value(),
                 station_alert_grace_s=self.sp_station_alert_grace.value(),
                 station_alert_repeat_min=self.sp_station_alert_repeat.value(),
                 station_alert_silence_min=self.sp_station_alert_silence.value(),
                 station_alerts_enabled=(None if self.chk_station_alerts.checkState() == Qt.PartiallyChecked else self.chk_station_alerts.isChecked()),
                 station_alert_recovered=self.chk_station_recovery.isChecked(),
                 station_alert_tray=self.chk_station_tray.isChecked(), station_alert_email=self.chk_station_email.isChecked(),
                 station_smtp_host=self.e_station_smtp_host.text().strip(), station_smtp_port=self.sp_station_smtp_port.value(),
                 station_smtp_security=self.cb_station_smtp_sec.currentData(), station_smtp_user=self.e_station_smtp_user.text().strip(),
                 station_smtp_pass=self.e_station_smtp_pass.text(), station_mail_from=self.e_station_mail_from.text().strip(),
                 station_mail_to=self.e_station_mail_to.text().strip(), station_alert_tg=self.chk_station_tg.isChecked(),
                 station_tg_token=self.e_station_tg_token.text().strip(), station_tg_chat=self.e_station_tg_chat.text().strip())
        return c

    def _accept(self):
        if getattr(self, "_station_vst_busy", False):
            QMessageBox.information(self, "Plugins da estação",
                                    "Aguarde a operação VST terminar antes de salvar as configurações.")
            return
        c = self.result_cfg()
        if not c["host"]:
            QMessageBox.warning(self, "Transmissão", "Informe o endereço do servidor.")
            return
        if c.get("audio_source_mode") == "input" and not c.get("audio_input_device"):
            QMessageBox.warning(self, "Fonte de áudio", "Selecione o dispositivo de entrada desta estação.")
            return
        if c.get("audio_source_mode") == "output" and not c.get("audio_output_device"):
            QMessageBox.warning(self, "Fonte de áudio", "Selecione o dispositivo de saída desta estação.")
            return
        if c["server_type"] not in ("icecast", "radioboss_cloud", "internal") and c["format"] in ("vorbis", "opus"):
            QMessageBox.warning(self, "Transmissão", "Shoutcast aceita apenas MP3 e AAC. "
                                                     "Escolha outro formato ou use Icecast.")
            return
        self._dialog_closing = True
        if not self._station_vst_chain_shared:
            # Em uma estação ainda não iniciada, o destino será criado a partir
            # da configuração serializada; encerra o host temporário do diálogo.
            _IO_POOL.start(_PluginJob(self.station_vst_chain.close))
        self.accept()
