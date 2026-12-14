"""Interface gráfica (PySide6)."""
import os
import shutil
import collections
import copy
import csv
import ctypes
import queue
import sys
import threading
import time

from PySide6.QtCore import QEvent, QByteArray, QRect, Qt, QTimer, QUrl, QObject, QRunnable, QThreadPool, Signal
from PySide6.QtGui import (QAction, QBrush, QColor, QDesktopServices, QFont, QGuiApplication, QIcon, QLinearGradient,
                           QPainter, QPixmap, QPen, QPalette, QImage)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox as _QtCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFileDialog, QColorDialog, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QRadioButton, QScrollArea, QSlider, QSplitter, QSpinBox, QSizePolicy, QSystemTrayIcon, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget, QStyle, QStyleOptionButton,
)

import alerts
import dsp
import rds
import themes
from version import AUTHOR, __version__
from widgets import Fader, LevelMeter, StationLedMeter, WheelGuard
import vstchain
from engine import (Destination, list_input_devices, list_output_devices, loopback_available,
                    recover_interrupted_recordings, diagnose_recording_history)
from settings import (data_dir, CUSTOM, PRESETS, PRESET_MAP, get_windows_startup, new_destination,
                      set_windows_startup)

class QCheckBox(_QtCheckBox):
    """Checkbox nativo com marca de seleção explícita, sem redesenhar o texto."""
    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isChecked():
            return
        option = QStyleOptionButton()
        self.initStyleOption(option)
        indicator = self.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, self)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(QPen(self.palette().color(QPalette.HighlightedText), 2.0,
                            Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        x, y, w, h = indicator.x(), indicator.y(), indicator.width(), indicator.height()
        painter.drawLine(x + int(w*.22), y + int(h*.53), x + int(w*.43), y + int(h*.72))
        painter.drawLine(x + int(w*.43), y + int(h*.72), x + int(w*.80), y + int(h*.29))
        painter.end()


SERVER_TYPES = [("Icecast 2 (2.4 ou superior)", "icecast"), ("Shoutcast v1", "shoutcast1"),
                ("Shoutcast v2", "shoutcast2"), ("RadioBOSS Cloud (compatível com Icecast)", "radioboss_cloud"),
                ("Iniciar servidor interno", "internal")]
SERVER_SHORT = {"icecast": "Icecast", "shoutcast1": "Shoutcast v1", "shoutcast2": "Shoutcast v2",
                "radioboss_cloud": "RadioBOSS Cloud", "internal": "Servidor interno"}
FORMATS = [("MP3", "mp3"), ("AAC-LC", "aac"), ("Ogg Vorbis (só Icecast)", "vorbis"), ("Opus (só Icecast)", "opus")]
FORMAT_SHORT = {"mp3": "MP3", "aac": "AAC-LC", "vorbis": "Vorbis", "opus": "Opus"}
BITRATES = [16, 20, 24, 32, 40, 48, 56, 64, 72, 80, 96, 128, 160, 192, 256, 320]
SAMPLERATES = [22050, 32000, 44100, 48000]

_AUDIO_DEVICE_CACHE = {"input": None, "output": None}

def resource(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


class _PluginJobSignals(QObject):
    finished = Signal(object, object)


class _VstStateSignals(QObject):
    changed = Signal()


class _PluginJob(QRunnable):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback
        self.signals = _PluginJobSignals()

    def run(self):
        try:
            self.signals.finished.emit(self.callback(), None)
        except Exception as exc:
            self.signals.finished.emit(None, exc)


def make_icon(live: bool) -> QIcon:
    pm = QPixmap(resource("icon.png"))
    if pm.isNull():
        pm = QPixmap(64, 64)
        pm.fill(QColor("#3b2a8f"))
    pm = pm.scaled(128, 128, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    if live:
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QColor("white"))
        p.setBrush(QColor("#e74c3c"))
        p.drawEllipse(76, 76, 46, 46)
        p.end()
    return QIcon(pm)


def validate_dest(c):
    if not c.get("host", "").strip():
        return "Informe o endereço do servidor."
    if c["server_type"] != "internal" and not c.get("password"):
        return "Informe a senha da fonte."
    if c["server_type"] not in ("icecast", "radioboss_cloud", "internal") and c["format"] in ("vorbis", "opus"):
        return "Shoutcast aceita apenas MP3 e AAC. Escolha outro formato ou use Icecast."
    return None


def _station_vst_configs_equal(left, right):
    """Compara somente o estado persistido da cadeia, sem consultar o host VST."""
    def signature(entries):
        return [(entry.get("path"), bool(entry.get("enabled", True)), entry.get("state"))
                for entry in (entries or [])]
    return signature(left) == signature(right)


# =============================================================================== diálogo de transmissão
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
        if parent is not None and hasattr(parent, "_vst_state_signals"):
            self.station_vst_chain.on_state_changed = parent._vst_state_signals.changed.emit
            if not self._station_vst_chain_shared:
                parent._transient_station_vst_chains[self.cfg.get("id")] = self.station_vst_chain
                self.finished.connect(lambda *_: parent._transient_station_vst_chains.pop(self.cfg.get("id"), None))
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
                ("Endereço (host)", self.e_host), ("Porta", self.sp_port), (None, self.lb_hint),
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
        self.chk_station_dsp = QCheckBox("Ativar processamento exclusivo desta estação")
        self.cb_station_dsp_preset = QComboBox()
        for name in dsp.PRESETS:
            self.cb_station_dsp_preset.addItem(name, name)
        self.lb_station_dsp_description = QLabel("")
        self.lb_station_dsp_description.setWordWrap(True)
        self.lb_station_dsp_description.setObjectName("hint")
        self.chk_station_dsp.toggled.connect(self._update_station_processing_controls)
        self.cb_station_dsp_preset.currentIndexChanged.connect(self._station_dsp_preset_changed)
        f.addRow(self.chk_station_dsp)
        f.addRow("Perfil próprio da estação:", self.cb_station_dsp_preset)
        f.addRow(self.lb_station_dsp_description)
        # A cadeia DSP nativa foi substituída pelo MGA Processador VST2.
        self.chk_station_dsp.hide()
        self.cb_station_dsp_preset.hide()
        self.lb_station_dsp_description.hide()
        processor_note = QLabel("O processamento interno foi desativado. Quando a DLL está disponível, esta estação carrega sua própria instância do MGA Processador VST2; ganho de saída e limiter final de segurança permanecem no Encoder.")
        processor_note.setWordWrap(True)
        processor_note.setObjectName("hint")
        f.addRow(processor_note)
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
        f.addRow("Plugins desta estação:", self.station_vst_list)
        f.addRow(vst_buttons)
        self.lb_station_vst_status = QLabel("")
        self.lb_station_vst_status.setObjectName("hint")
        f.addRow(self.lb_station_vst_status)
        vst_note = QLabel("Dê duplo clique em um plugin para abrir sua janela de configuração. Ela permanece aberta mesmo quando você fecha as configurações da estação; feche-a pela própria janela do plugin. Use o bypass para desviar o áudio sem remover o plugin.")
        vst_note.setWordWrap(True); vst_note.setObjectName("hint")
        f.addRow(vst_note)
        note = QLabel("Cada estação processa somente o áudio de sua própria fonte, com estado de dinâmica, preset e limitador independentes. Alterar o perfil de uma estação não modifica as demais.")
        note.setWordWrap(True); note.setObjectName("hint")
        f.addRow(note)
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
        QThreadPool.globalInstance().start(job)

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
            QThreadPool.globalInstance().start(_PluginJob(chain.close))

    def _close_station_vst_editor_chain(self):
        self._queue_station_vst_cleanup()

    def _restore_station_vst_chain(self):
        self._queue_station_vst_cleanup()

    def _update_station_processing_controls(self, *_):
        enabled = self.chk_station_dsp.isChecked()
        self.cb_station_dsp_preset.setEnabled(enabled)

    def _station_dsp_preset_changed(self, *_):
        if not hasattr(self, "cb_station_dsp_preset"):
            return
        description = dsp.PRESETS.get(self.cb_station_dsp_preset.currentData(), ("", {}))[0]
        self.lb_station_dsp_description.setText(description)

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
        QThreadPool.globalInstance().start(job)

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
        self.chk_station_dsp.setChecked(bool(c.get("station_dsp_enabled", True)))
        dsp_index = self.cb_station_dsp_preset.findData(c.get("station_dsp_preset", "MGA | Equilíbrio"))
        self.cb_station_dsp_preset.setCurrentIndex(max(0, dsp_index))
        self._update_station_processing_controls()
        self._station_dsp_preset_changed()
        if not self._station_vst_chain_shared:
            # Não carrega DLLs VST dentro do construtor da janela: alguns plugins
            # demoram para inicializar e deixavam o diálogo branco/bloqueado.
            self._pending_station_vst_entries = list(c.get("station_vst_plugins", []) or [])
            default_plugin = Destination._bundled_mga_processor_path()
            if default_plugin and not any(
                os.path.basename(str(item.get("path", ""))).lower() == "mga processador.dll"
                for item in self._pending_station_vst_entries
            ):
                self._pending_station_vst_entries.insert(
                    0, {"path": default_plugin, "enabled": True, "state": None}
                )
            if self._pending_station_vst_entries:
                QTimer.singleShot(0, self._load_initial_station_vst)
        self._station_vst_refresh()
        self._format_compat()

    def result_cfg(self):
        c = dict(self.cfg)
        c.update(name=self.e_name.text().strip() or "Transmissão", auto_start=self.chk_auto.isChecked(),
                 server_type=self.cb_type.currentData(), host=self.e_host.text().strip(), port=self.sp_port.value(),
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
                 station_dsp_enabled=self.chk_station_dsp.isChecked(),
                 station_dsp_preset=self.cb_station_dsp_preset.currentData(),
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
            QThreadPool.globalInstance().start(_PluginJob(self.station_vst_chain.close))
        self.accept()


class WatermarkPage(QWidget):
    """Fundo do console com o símbolo isolado do MGA, sem o quadrado do ícone."""
    def __init__(self, image_path, parent=None):
        super().__init__(parent)
        source = QImage(image_path).convertToFormat(QImage.Format_ARGB32)
        # Remove o fundo roxo do ícone e conserva somente as ondas azuis,
        # o núcleo branco e o indicador vermelho. Assim a marca-d'água não
        # vira um quadrado borrado no meio da tela.
        for yy in range(source.height()):
            for xx in range(source.width()):
                color = source.pixelColor(xx, yy)
                hue, saturation, value, _ = color.getHsvF()
                keep_blue = 0.49 <= hue <= 0.63 and saturation > 0.25 and value > 0.35
                keep_red = (hue <= 0.035 or hue >= 0.955) and saturation > 0.45 and value > 0.35
                keep_white = saturation < 0.16 and value > 0.82
                if not (keep_blue or keep_red or keep_white):
                    color.setAlpha(0)
                    source.setPixelColor(xx, yy, color)
        self._watermark = QPixmap.fromImage(source)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAutoFillBackground(False)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._watermark.isNull():
            return
        side = max(210, min(370, int(min(max(self.width(), 1), max(self.height(), 1)) * 0.40)))
        mark = self._watermark.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.setOpacity(0.105)
        x = (self.width() - mark.width()) // 2
        # Keep the watermark in the open lower half of the console, behind empty space.
        y = min(max(105, int(self.height() * 0.42)), max(0, self.height() - mark.height() - 12))
        painter.drawPixmap(x, y, mark)
        painter.end()


# =============================================================================== janela principal
class MainWindow(QMainWindow):
    def __init__(self, settings, engine):
        super().__init__()
        self.s, self.cfg, self.engine = settings, settings.data, engine
        self.chain = engine.chain
        self._transient_station_vst_chains = {}
        self._system_shutdown = False
        self._startup_sync_error = None
        self._vst_state_signals = _VstStateSignals(self)
        self._vst_state_signals.changed.connect(self._schedule_vst_recovery_checkpoint)
        self.chain.on_state_changed = self._vst_state_signals.changed.emit
        self.engine.vst_state_changed = self._vst_state_signals.changed.emit
        if sys.platform == "win32":
            ok, err = set_windows_startup(True, bool(self.cfg.get("start_minimized", True)))
            self.cfg["start_with_windows"] = True
            self._startup_sync_error = err if not ok else None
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
        self._vst_checkpoint_timer = QTimer(self)
        self._vst_checkpoint_timer.setSingleShot(True)
        self._vst_checkpoint_timer.timeout.connect(self._start_recovery_checkpoint)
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
        # Atualização exclusiva dos medidores: não depende do ciclo geral da interface.
        self.meter_timer = QTimer(self)
        self.meter_timer.setInterval(33)
        self.meter_timer.timeout.connect(self._refresh_meters)
        # Só será iniciado quando a janela estiver visível (showEvent).
        # Checkpoint periódico: consulta estados VST fora da thread gráfica.
        self._recovery_checkpoint_busy = False
        self._recovery_checkpoint_timer = QTimer(self)
        self._recovery_checkpoint_timer.timeout.connect(self._start_recovery_checkpoint)
        self._recovery_checkpoint_timer.start(15000)
        self._wheel_guard = WheelGuard(self)                  # roda do mouse rola a página em vez de mexer em campos
        QApplication.instance().installEventFilter(self._wheel_guard)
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
        if self._startup_sync_error:
            self._log_line("[Inicialização] Não foi possível ativar a inicialização automática do Windows: " + self._startup_sync_error)
        if self.s.load_error:
            self._log_line("[Recuperação] " + self.s.load_error)
            QMessageBox.warning(self, "Recuperação das configurações", self.s.load_error)
        if self.cfg.get("resume_on_launch") and self.cfg.get("resume_destination_ids"):
            QTimer.singleShot(1800, self._resume_interrupted_destinations)
        elif self.cfg.get("connect_on_open"):
            QTimer.singleShot(1500, lambda: self.start_all(auto=True))

    # ================================================================ construção da UI
    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        v = QVBoxLayout(root)

        pr = QHBoxLayout()
        pr.addWidget(QLabel("Perfil:"))
        self.cb_profile = QComboBox()
        self.cb_profile.setMinimumWidth(200)
        self.cb_profile.activated.connect(self._profile_selected)
        b1, b2 = QPushButton("Salvar perfil…"), QPushButton("Excluir")
        b1.clicked.connect(self._profile_save)
        b2.clicked.connect(self._profile_delete)
        pr.addWidget(self.cb_profile)
        pr.addWidget(b1)
        pr.addWidget(b2)
        pr.addStretch()
        # Temas possuem uma página própria na navegação principal.

        # botões que abrem as janelas de configuração
        sr = QHBoxLayout()
        self._page_buttons = {}
        for key, text in (("source", "Detecção de sinal"),
                          ("alerts", "Alertas"), ("opts", "Opções"), ("status", "Status"), ("log", "Log")):
            btn = QPushButton(text)
            btn.setMinimumHeight(30)
            btn.clicked.connect(lambda _=False, k=key: self.open_page(k))
            sr.addWidget(btn)
            self._page_buttons[key] = btn
        # Os atalhos de configuração ficam na área Configurações.

        card = QFrame()
        card.setObjectName("card")
        g = QGridLayout(card)
        g.setContentsMargins(9, 5, 9, 5)
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(1)
        self.lb_state = QLabel("● PARADO")
        self.lb_state.setObjectName("state")
        g.addWidget(self.lb_state, 0, 0, 1, 2)
        self.lb_status = QLabel("")
        self.lb_status.setObjectName("hint")
        self.lb_status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        g.addWidget(self.lb_status, 0, 2, 1, 2)

        def stat(col, caption):
            c = QLabel(caption)
            c.setObjectName("cap")
            n = QLabel("—")
            n.setObjectName("big")
            g.addWidget(c, 1, col)
            g.addWidget(n, 2, col)
            return n
        self.lb_listeners = stat(0, "OUVINTES AGORA (TOTAL)")
        self.lb_peak = stat(1, "PICO DE OUVINTES")
        self.lb_uptime = stat(2, "NO AR HÁ")
        self.lb_uptime.setText("00:00:00")
        reset = QPushButton("zerar picos")
        reset.clicked.connect(self._reset_peak)
        g.addWidget(reset, 2, 3, Qt.AlignBottom)
        # Coluna esquerda: indicadores, VU e faders empilhados.
        dashboard = QWidget()
        dashboard.setObjectName("monitorColumn")
        dashboard.setMinimumWidth(470)
        dashboard.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        dashboard_layout = QVBoxLayout(dashboard)
        dashboard_layout.setContentsMargins(0, 0, 0, 0)
        dashboard_layout.setSpacing(7)
        dashboard_layout.addWidget(card)

        # VU ocupa uma faixa própria, acima dos controles de ganho.
        mix = QFrame()
        mix.setObjectName("card")
        mix_layout = QVBoxLayout(mix)
        mix_layout.setContentsMargins(8, 8, 8, 8)
        mix_layout.setSpacing(8)

        self.meter = LevelMeter()
        self.meter.setMinimumWidth(0)
        self.meter.setMinimumHeight(82)
        self.meter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        mix_layout.addWidget(self.meter)

        # Faders ficam um abaixo do outro, mantendo escala e mostrador legíveis.
        faders = QWidget()
        faders_layout = QVBoxLayout(faders)
        faders_layout.setContentsMargins(0, 0, 0, 0)
        faders_layout.setSpacing(5)

        cap_in = QLabel("ENTRADA · PRÉ-PROCESSADOR")
        cap_in.setObjectName("cap")
        cap_in.setFixedHeight(18)
        cap_in.setWordWrap(False)
        faders_layout.addWidget(cap_in)

        self.sp_gain = Fader(compact=True)
        self.sp_gain.setMinimumWidth(0)
        self.sp_gain.setFixedHeight(78)
        self.sp_gain.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.sp_gain.setToolTip("Ganho de entrada: ajusta o áudio capturado antes do MGA Processador VST2. Duplo clique = 0 dB.")
        self.sp_gain.valueChanged.connect(self._apply_gain)
        faders_layout.addWidget(self.sp_gain)

        cap_out = QLabel("SAÍDA · PÓS-PROCESSADOR")
        cap_out.setObjectName("cap")
        cap_out.setFixedHeight(18)
        cap_out.setWordWrap(False)
        faders_layout.addWidget(cap_out)

        self.sp_output_gain = Fader(compact=True)
        self.sp_output_gain.setMinimumWidth(0)
        self.sp_output_gain.setFixedHeight(78)
        self.sp_output_gain.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.sp_output_gain.setToolTip("Ganho de saída: ajusta o áudio depois do MGA Processador VST2, imediatamente antes do stream. Duplo clique = 0 dB.")
        self.sp_output_gain.valueChanged.connect(self._apply_output_gain)
        faders_layout.addWidget(self.sp_output_gain)
        mix_layout.addWidget(faders)
        dashboard_layout.addWidget(mix)

        # Comandos de transmissão permanecem na coluna de monitoramento.
        row = QHBoxLayout()
        row.setSpacing(6)
        self.btn_start = QPushButton("▶  INICIAR TODAS")
        self.btn_stop = QPushButton("■  PARAR TODAS")
        for b, col, hover, pressed in ((self.btn_start, "#1f9d55", "#26b765", "#167a40"),
                                       (self.btn_stop, "#c0392b", "#df493b", "#962d23")):
            b.setMinimumHeight(42)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                f"QPushButton{{font-size:13px;font-weight:600;background:{col};color:white;border:1px solid transparent;border-radius:8px;padding:7px 8px;}}"
                f"QPushButton:hover{{background:{hover};border:1px solid rgba(255,255,255,150);}}"
                f"QPushButton:pressed{{background:{pressed};border:1px solid rgba(0,0,0,100);padding-top:9px;padding-bottom:5px;}}"
                f"QPushButton:disabled{{background:#666;color:#bbb;}}"
            )
            row.addWidget(b)
        self.btn_start.clicked.connect(lambda: self.start_all(auto=False))
        self.btn_stop.clicked.connect(self.stop_all)
        dashboard_layout.addLayout(row)
        dashboard_layout.addStretch(1)

        # Coluna direita: lista independente, com rolagem própria.
        box = QGroupBox("Estações cadastradas")
        box.setMinimumWidth(340)
        box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        bl = QVBoxLayout(box)
        self.tbl = QTableWidget(0, 2)
        self.tbl.setHorizontalHeaderLabels(["Destino", "Estado"])
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setMinimumHeight(120)
        self.tbl.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.tbl.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tbl.verticalHeader().setDefaultSectionSize(29)
        self.tbl.itemChanged.connect(self._dest_checked)
        self.tbl.itemDoubleClicked.connect(lambda *_: self._edit_dest())
        self.tbl.hide()  # modelo interno compatível com as ações existentes
        self.station_scroll = QScrollArea()
        self.station_scroll.setWidgetResizable(True)
        self.station_scroll.setFrameShape(QFrame.NoFrame)
        self.station_scroll.setStyleSheet("QScrollArea{background:transparent;border:0;} QScrollArea>QWidget>QWidget{background:transparent;}")
        self.station_scroll.viewport().setAttribute(Qt.WA_TranslucentBackground, True)
        self.station_scroll.viewport().setStyleSheet("background:transparent;")
        self.station_cards_host = QWidget()
        self.station_cards_host.setObjectName("stationCardsHost")
        self.station_cards_layout = QVBoxLayout(self.station_cards_host)
        self.station_cards_layout.setContentsMargins(2, 2, 2, 2)
        self.station_cards_layout.setSpacing(8)
        self.station_scroll.setWidget(self.station_cards_host)
        bl.addWidget(self.station_scroll, 1)
        br = QHBoxLayout()
        br.setSpacing(5)
        for text, fn in (("Editar", self._edit_dest), ("Duplicar", self._dup_dest),
                         ("Remover", self._remove_dest)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            br.addWidget(b)
        br.addStretch()
        bl.addLayout(br)

        # Navegação principal inspirada no Cirrus Console: marca à esquerda e
        # atalhos de Dashboard/Configurações no canto superior direito.
        app_header = QHBoxLayout()
        app_header.setContentsMargins(10, 2, 10, 8)
        brand_icon = QLabel()
        brand_icon.setObjectName("brandIcon")
        brand_icon.setPixmap(QPixmap(resource("icon.png")).scaled(42, 42, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        brand_icon.setFixedSize(46, 46)
        app_header.addWidget(brand_icon)
        brand_box = QVBoxLayout()
        brand_box.setContentsMargins(0, 0, 0, 0)
        brand_box.setSpacing(0)
        brand = QLabel("MGA Encoder 4.0")
        brand.setObjectName("appBrand")
        brand_subtitle = QLabel("BROADCAST  ·  STREAMING  ·  PROCESSAMENTO DE ÁUDIO")
        brand_subtitle.setObjectName("brandSubtitle")
        brand_box.addWidget(brand)
        brand_box.addWidget(brand_subtitle)
        app_header.addLayout(brand_box)
        app_header.addStretch(1)
        self.nav_themes = QPushButton("◐  Temas")
        self.nav_stations = QPushButton("▦  Estações")
        self.nav_settings = QPushButton("⚙  Configurações")
        for nav in (self.nav_themes, self.nav_stations, self.nav_settings):
            nav.setCheckable(True)
            nav.setMinimumHeight(44)
            nav.setMinimumWidth(132)
            nav.setCursor(Qt.PointingHandCursor)
            nav.setObjectName("mainNavButton")
            app_header.addWidget(nav)
        v.addLayout(app_header)
        brand_rule = QFrame()
        brand_rule.setObjectName("brandRule")
        brand_rule.setFixedHeight(3)
        v.addWidget(brand_rule)

        self.main_tabs = QTabWidget()
        self.main_tabs.setObjectName("mainNavigation")
        self.main_tabs.setDocumentMode(True)
        self.main_tabs.tabBar().hide()
        self.nav_themes.clicked.connect(lambda: self._navigate_main(2))
        self.nav_stations.clicked.connect(lambda: self._navigate_main(0))
        self.nav_settings.clicked.connect(lambda: self._navigate_main(1))
        self.main_tabs.currentChanged.connect(self._sync_main_navigation)
        self._sync_main_navigation(0)

        # Estações: lista horizontal de faixas expansíveis, uma por destino.
        stations_page = WatermarkPage(resource("icon.png"))
        stations_layout = QVBoxLayout(stations_page)
        stations_layout.setContentsMargins(12, 12, 12, 12)
        stations_layout.setSpacing(8)
        stations_header = QHBoxLayout()
        section_titles = QVBoxLayout()
        section_titles.setSpacing(1)
        section_title = QLabel("CENTRAL DE TRANSMISSÃO")
        section_title.setObjectName("sectionTitle")
        section_note = QLabel("Gerencie suas rádios, monitore o áudio e controle cada transmissão individualmente.")
        section_note.setObjectName("sectionSubtitle")
        section_note.setWordWrap(True)
        section_titles.addWidget(section_title)
        section_titles.addWidget(section_note)
        stations_header.addLayout(section_titles, 1)
        add_station_btn = QPushButton("＋  ADICIONAR ESTAÇÃO")
        add_station_btn.setMinimumHeight(48)
        add_station_btn.setMinimumWidth(205)
        add_station_btn.setCursor(Qt.PointingHandCursor)
        add_station_btn.setObjectName("addStationButton")
        add_station_btn.clicked.connect(self._add_dest)
        stations_header.addWidget(add_station_btn, 0, Qt.AlignVCenter)
        stations_layout.addLayout(stations_header)
        section_rule = QFrame()
        section_rule.setObjectName("sectionRule")
        section_rule.setFixedHeight(1)
        stations_layout.addWidget(section_rule)
        stations_layout.addWidget(self.station_scroll, 1)
        self.main_tabs.addTab(stations_page, "Estações")

        # Página legada mantida oculta; a navegação não oferece mais o painel geral.
        dashboard_page = QWidget()
        dashboard_layout_page = QVBoxLayout(dashboard_page)
        dashboard_layout_page.setContentsMargins(12, 12, 12, 12)
        dashboard_layout_page.setSpacing(10)
        self.dashboard_summary = {}
        summary_row = QHBoxLayout()
        summary_row.setSpacing(8)
        for key, title in (("stations", "ESTAÇÕES"), ("live", "NO AR"), ("issues", "COM FALHA"), ("traffic", "DADOS ENVIADOS")):
            tile = QFrame()
            tile.setObjectName("card")
            tile_layout = QVBoxLayout(tile)
            tile_layout.setContentsMargins(12, 9, 12, 9)
            cap = QLabel(title)
            cap.setObjectName("cap")
            value = QLabel("0")
            value.setObjectName("big")
            tile_layout.addWidget(cap)
            tile_layout.addWidget(value)
            summary_row.addWidget(tile, 1)
            self.dashboard_summary[key] = value
        dashboard_layout_page.addLayout(summary_row)
        dashboard_layout_page.addWidget(dashboard, 1)
        events_group = QGroupBox("Eventos recentes")
        events_layout = QVBoxLayout(events_group)
        events_top = QHBoxLayout()
        events_top.addWidget(QLabel("Conexões, falhas, reconexões e mensagens do motor"))
        events_top.addStretch(1)
        clear_events = QPushButton("Limpar visualização")
        clear_events.clicked.connect(lambda: self.dashboard_events.clear())
        events_top.addWidget(clear_events)
        events_layout.addLayout(events_top)
        self.dashboard_events = QPlainTextEdit()
        self.dashboard_events.setReadOnly(True)
        self.dashboard_events.setMaximumBlockCount(250)
        self.dashboard_events.setMinimumHeight(120)
        self.dashboard_events.setPlaceholderText("Os eventos operacionais aparecerão aqui.")
        events_layout.addWidget(self.dashboard_events)
        dashboard_layout_page.addWidget(events_group)
        # O antigo painel geral deixa de integrar a navegação. O objeto é mantido
        # oculto apenas para compatibilidade com os componentes legados de estado.
        self._legacy_dashboard_page = dashboard_page

        # Configurações: perfil, tema e janelas especializadas já existentes.
        settings_page = QWidget()
        settings_layout_page = QVBoxLayout(settings_page)
        settings_layout_page.setContentsMargins(14, 14, 14, 14)
        settings_layout_page.setSpacing(12)
        settings_heading = QLabel("Configurações do MGA Encoder")
        settings_heading.setStyleSheet("font-size:20px;font-weight:700;")
        settings_layout_page.addWidget(settings_heading)
        profile_group = QGroupBox("Perfis de configuração")
        profile_layout = QVBoxLayout(profile_group)
        profile_layout.addLayout(pr)
        settings_layout_page.addWidget(profile_group)
        pages_group = QGroupBox("Configuração do sistema")
        pages_layout = QGridLayout(pages_group)
        page_specs = (("source", "Fonte para início automático"),
                      ("alerts", "Alertas"), ("opts", "Opções"),
                      ("status", "Saúde e histórico"), ("log", "Registro de eventos"))
        for i, (key, label) in enumerate(page_specs):
            btn = self._page_buttons[key]
            btn.setMinimumHeight(42)
            pages_layout.addWidget(btn, i // 2, i % 2)
        settings_layout_page.addWidget(pages_group)
        settings_layout_page.addStretch(1)
        about_button = QPushButton("Sobre o MGA Encoder")
        about_button.clicked.connect(lambda: self.open_page("about"))
        settings_layout_page.addWidget(about_button)
        self.main_tabs.addTab(settings_page, "Configurações")

        themes_page = QWidget()
        themes_layout = QVBoxLayout(themes_page)
        themes_layout.setContentsMargins(18, 18, 18, 18)
        themes_layout.setSpacing(12)
        themes_heading = QLabel("Temas e aparência")
        themes_heading.setStyleSheet("font-size:20px;font-weight:700;")
        themes_layout.addWidget(themes_heading)
        theme_group = QGroupBox("Escolha a aparência do MGA Encoder")
        theme_group_layout = QVBoxLayout(theme_group)
        self.cb_theme = QComboBox()
        self.cb_theme.setMinimumHeight(38)
        self.cb_theme.setMinimumWidth(260)
        for theme_name in themes.THEMES:
            self.cb_theme.addItem(theme_name)
        self.cb_theme.activated.connect(lambda _: self._theme_chosen())
        theme_group_layout.addWidget(self.cb_theme)
        theme_note = QLabel("O tema escolhido é aplicado a toda a interface. As cores personalizadas das estações continuam independentes do tema geral.")
        theme_note.setWordWrap(True)
        theme_note.setObjectName("hint")
        theme_group_layout.addWidget(theme_note)
        themes_layout.addWidget(theme_group)
        themes_layout.addStretch(1)
        self.main_tabs.addTab(themes_page, "Temas")

        v.addWidget(self.main_tabs, 1)
        self.main_tabs.setCurrentIndex(0)
        self.setObjectName("mgaMainWindow")

        self._build_pages()
        for control in self.findChildren(QPushButton):
            control.setCursor(Qt.PointingHandCursor)

    def _build_pages(self):
        """Cada configuração vive na sua própria janela (abre pelos botões do alto da tela principal)."""
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(500)
        self._pages = {}
        specs = (("source", "Fonte de áudio", self._build_source_tab(), (660, 440)),
                 ("proc", "Processamento — predefinições e plugins", self._build_proc_tab(), (800, 760)),
                 ("alerts", "Alertas — avisar quando a transmissão cair", self._build_alerts_tab(), (780, 800)),
                 ("about", "Sobre o MGA Encoder", self._build_about_tab(), (680, 520)),
                 ("opts", "Opções", self._build_options_tab(), (760, 700)),
                 ("status", "Status das transmissões", self._build_status_tab(), (780, 680)),
                 ("log", "Log", self.log, (800, 500)))
        for key, title, page, size in specs:
            dlg = QDialog(self)
            dlg.setWindowTitle(f"MGA Encoder — {title}")
            dlg.setSizeGripEnabled(True)
            dlg.setModal(False)
            lay = QVBoxLayout(dlg)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.addWidget(page if key == "log" else self._scrolled(page))
            dlg.setAttribute(Qt.WA_DeleteOnClose, False)
            min_width, min_height = (680, 620) if key == "opts" else (560, 420)
            dlg.setMinimumSize(min_width, min_height)
            dlg.resize(*size)
            self._pages[key] = dlg
            # Keep the modeless options windows alive when the user resizes them.
            dlg.installEventFilter(self)

    def open_page(self, key):
        dlg = self._pages[key]
        if not dlg.isVisible():
            saved = self.cfg.get("page_geoms", {}).get(key)
            if saved:
                try:
                    restored = dlg.restoreGeometry(QByteArray.fromBase64(saved.encode()))
                    frame = dlg.frameGeometry()
                    screens = [screen.availableGeometry() for screen in QGuiApplication.screens()]
                    visible = any(area.intersects(frame) for area in screens)
                    if (not restored or not visible or frame.width() < 560 or frame.height() < 420):
                        dlg.resize(700 if key == "opts" else dlg.width(), 580 if key == "opts" else dlg.height())
                        area = QGuiApplication.primaryScreen().availableGeometry()
                        dlg.move(max(area.left(), min(dlg.x(), area.right()-dlg.width()+1)),
                                 max(area.top(), min(dlg.y(), area.bottom()-dlg.height()+1)))
                except Exception:
                    dlg.resize(700 if key == "opts" else dlg.width(), 580 if key == "opts" else dlg.height())
            else:                                           # primeira vez: ao lado da principal se couber (não cobre o VU)
                a = QGuiApplication.primaryScreen().availableGeometry()
                fg = self.frameGeometry()
                x = fg.right() + 8
                if x + dlg.width() > a.right():
                    x = max(a.left(), fg.left() - dlg.width() - 8)
                if x < a.left():
                    x = min(fg.left() + 60, a.right() - dlg.width())
                dlg.move(x, fg.top() + 30)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        if key == "status":
            self._update_status(force=True)


    @staticmethod
    def _scrolled(page):
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        sa.setWidget(page)
        return sa

    # ---------------------------------------------------------------- status das transmissões
    def _build_status_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        top = QHBoxLayout()
        top.addWidget(QLabel("Transmissão:"))
        self.cb_status = QComboBox()
        self.cb_status.setMinimumWidth(240)
        self.cb_status.activated.connect(lambda _: self._update_status(force=True))
        top.addWidget(self.cb_status)
        top.addStretch()
        b = QPushButton("Abrir arquivo de eventos")
        b.clicked.connect(self._open_event_log)
        top.addWidget(b)
        report = QPushButton("Exportar relatório CSV")
        report.clicked.connect(self._export_report)
        top.addWidget(report)
        v.addLayout(top)
        self.status_summary_label = QLabel("Saúde das transmissões: aguardando dados")
        self.status_summary_label.setWordWrap(True)
        self.status_summary_label.setObjectName("hint")
        v.addWidget(self.status_summary_label)
        form = QFormLayout()
        self.st = {}
        for key, label in (("estado", "Estado"), ("servidor", "Servidor"), ("formato", "Formato / qualidade"),
                           ("iniciou", "Iniciou em"), ("noar", "No ar há"), ("parou", "Parou em"),
                           ("dados", "Dados enviados"), ("taxa", "Taxa de envio"), ("ouvintes", "Ouvintes"),
                           ("reconexoes", "Reconexões / tentativas"), ("erro", "Último erro")):
            lb = QLabel("—")
            lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lb.setWordWrap(True)
            self.st[key] = lb
            form.addRow(label + ":", lb)
        v.addLayout(form)
        v.addWidget(QLabel("Diagnóstico da fonte de áudio"))
        diag_form = QFormLayout()
        self.diag_labels = {}
        for key, label in (("fonte", "Dispositivo"), ("captura", "Formato capturado"),
                           ("callback", "Saúde da captura"), ("fila", "Fila de áudio"),
                           ("clipping", "Clipping na entrada"), ("dsp", "Processamento VST"),
                           ("tempo_dsp", "Tempo de processamento VST"), ("clip_saida", "Sobrecarga na saída"),
                           ("ffmpeg", "Codificador FFmpeg")):
            lb = QLabel("—")
            lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lb.setWordWrap(True)
            self.diag_labels[key] = lb
            diag_form.addRow(label + ":", lb)
        v.addLayout(diag_form)
        v.addWidget(QLabel("Histórico de eventos (mais recentes primeiro):"))
        self.ev_tbl = QTableWidget(0, 3)
        self.ev_tbl.setHorizontalHeaderLabels(["Data / hora", "Tipo", "Evento"])
        self.ev_tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.ev_tbl.verticalHeader().setVisible(False)
        self.ev_tbl.setMinimumHeight(140)
        hh = self.ev_tbl.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        v.addWidget(self.ev_tbl, 1)
        n = QLabel("Os eventos também ficam gravados em eventos.log (pasta de configurações), para você conferir "
                   "depois, por exemplo de manhã.")
        n.setObjectName("hint")
        n.setWordWrap(True)
        v.addWidget(n)
        return w

    @staticmethod
    def _fmt_dt(ts):
        return time.strftime("%d/%m %H:%M:%S", time.localtime(ts)) if ts else "—"

    @staticmethod
    def _fmt_dur(sec):
        sec = int(max(0, sec))
        d, r = divmod(sec, 86400)
        return (f"{d}d " if d else "") + f"{r // 3600:02d}:{r % 3600 // 60:02d}:{r % 60:02d}"

    @staticmethod
    def _fmt_bytes(n):
        for unit, div in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
            if n >= div:
                return f"{n / div:.1f} {unit}"
        return f"{n} bytes"

    def _sample_rates(self):
        """Taxa de envio (kbps) medida a cada ~2 s para cada transmissão."""
        now = time.time()
        for d in self.engine.dests.values():
            if not d.running:
                self._rates.pop(d.id, None)
                continue
            t0, b0, r = self._rates.get(d.id, (now, d.bytes_sent, 0.0))
            if now - t0 >= 2.0:
                r = max(0.0, (d.bytes_sent - b0) * 8 / (now - t0) / 1000.0)
                self._rates[d.id] = (now, d.bytes_sent, r)
            else:
                self._rates[d.id] = (t0, b0, r)

    def _update_status(self, force=False):
        cfgs = self._dests()
        all_dests = list(self.engine.dests.values())
        live_count = sum(1 for x in all_dests if x.running and x.connected)
        running_count = sum(1 for x in all_dests if x.running)
        error_count = sum(1 for x in all_dests if x.last_error)
        reconnect_count = sum(int(getattr(x, "reconnects", 0)) for x in all_dests)
        total_bytes = sum(int(getattr(x, "bytes_sent", 0)) for x in all_dests)
        dg_all = self.engine.diagnostics()
        health = "CRÍTICO" if error_count or (running_count and not live_count) else ("ATENÇÃO" if running_count != live_count else "NORMAL")
        if hasattr(self, "status_summary_label"):
            self.status_summary_label.setText(
                f"SAÚDE: {health}    |    NO AR: {live_count}/{running_count}    |    FALHAS: {error_count}    |    RECONEXÕES: {reconnect_count}    |    DADOS ENVIADOS: {self._fmt_bytes(total_bytes)}    |    ENCODERS: {dg_all.get('encoder_processes', 0)} ativos")
        names = [c["name"] for c in cfgs]
        have = [self.cb_status.itemText(i) for i in range(self.cb_status.count())]
        if names != have:
            cur = self.cb_status.currentText()
            self.cb_status.clear()
            self.cb_status.addItems(names)
            if cur in names:
                self.cb_status.setCurrentText(cur)
        i = self.cb_status.currentIndex()
        if not 0 <= i < len(cfgs):
            for lb in self.st.values():
                lb.setText("—")
            self.ev_tbl.setRowCount(0)
            dg = self.engine.diagnostics()
            if dg["capturing"]:
                age = (time.time() - dg["last_callback"]) if dg["last_callback"] else None
                self.diag_labels["fonte"].setText(f"{dg['capture_kind'].capitalize()}: {dg['device']}")
                self.diag_labels["captura"].setText(f"{dg['sample_rate']} Hz · {dg['channels']} canal(is)")
                self.diag_labels["callback"].setText("Aguardando blocos" if age is None else f"Último bloco há {age:.1f} s · {dg['queue_drops']} descarte(s) · {dg['input_overflows']} overflow(s) · {dg['input_underflows']} underflow(s)")
                self.diag_labels["fila"].setText(f"{dg['queue_size']}/{dg['queue_capacity']} blocos · pico {dg['max_queue']} · {dg['capture_errors']} erro(s) de captura")
                self.diag_labels["clipping"].setText(f"{dg['clipped_samples']} amostra(s) em nível próximo de 0 dBFS")
                self.diag_labels["dsp"].setText("Falha registrada" if dg["dsp_faulted"] else "Sem falha registrada")
                self.diag_labels["tempo_dsp"].setText(f"Último bloco {dg['last_processing_ms']:.2f} ms · pico {dg['max_processing_ms']:.2f} ms")
                self.diag_labels["clip_saida"].setText(f"{dg['output_clip_samples']} amostra(s) acima de 0 dBFS antes da proteção")
                self.diag_labels["ffmpeg"].setText(("Disponível" if dg["ffmpeg_available"] else "Não encontrado") + f" · {dg['encoder_processes']} encoder(s) ativo(s)")
            else:
                for lb in self.diag_labels.values():
                    lb.setText("Captura não iniciada")
                    lb.setStyleSheet("")
                self.diag_labels["ffmpeg"].setText("Disponível" if dg["ffmpeg_available"] else "Não encontrado")
            return
        c = cfgs[i]
        d = self.engine.dests.get(c["id"])
        t = self.theme
        now = time.time()
        stat = self.st
        if d is None:
            stat["estado"].setText("Nunca iniciada nesta sessão")
        elif d.running:
            ok = d.connected
            stat["estado"].setText(f"<b style='color:{t['good'] if ok else t['warn']}'>"
                                   f"{'● NO AR' if ok else '● ' + d.status}</b>")
        else:
            stat["estado"].setText(f"<b style='color:{t['muted']}'>● Parada</b>")
        stat["servidor"].setText(f"{self._srv_text(c)}   (usuário {c['username']})" if c["server_type"] == "icecast"
                                 else self._srv_text(c))
        stat["formato"].setText(f"{self._fmt_text(c)} · {c['samplerate']} Hz")
        stat["iniciou"].setText(self._fmt_dt(d.started_at) if d and d.started_at else "—")
        stat["noar"].setText(self._fmt_dur(now - d.connected_since) if d and d.running and d.connected_since else "—")
        stat["parou"].setText(self._fmt_dt(d.stopped_at) if d and d.stopped_at and not d.running else "—")
        if d and d.started_at:
            up = max(1.0, (now if d.running else (d.stopped_at or now)) - d.started_at)
            avg = d.bytes_sent * 8 / up / 1000.0
            cur = self._rates.get(d.id, (0, 0, 0.0))[2] if d.running else 0.0
            stat["dados"].setText(f"{self._fmt_bytes(d.bytes_sent)} nesta sessão")
            stat["taxa"].setText(f"agora {cur:.0f} kbps · média {avg:.0f} kbps · ≈ {avg * 450 / 1000:.0f} MB por hora")
        else:
            stat["dados"].setText("—")
            stat["taxa"].setText("—")
        listeners = "—" if not d or not d.running or d.listeners is None else str(d.listeners)
        stat["ouvintes"].setText(f"{listeners}  (pico {c.get('peak', 0) or '—'})")
        stat["reconexoes"].setText((f"{d.reconnects} reconexã{'o' if d.reconnects == 1 else 'ões'} · "
                                     f"{d.attempts} tentativa{'' if d.attempts == 1 else 's'}") if d else "—")
        stat["erro"].setText(f"{self._fmt_dt(d.last_error_t)} — {d.last_error}" if d and d.last_error else "Nenhum")
        # Diagnóstico global da captura, independente do destino selecionado.
        dg = self.engine.diagnostics()
        if dg["capturing"]:
            self.diag_labels["fonte"].setText(f"{dg['capture_kind'].capitalize()}: {dg['device']}")
            self.diag_labels["captura"].setText(f"{dg['sample_rate']} Hz · {dg['channels']} canal(is) · interno 48.000 Hz estéreo")
            age = (now - dg["last_callback"]) if dg["last_callback"] else None
            health = (f"Último bloco há {age:.1f} s" if age is not None else "Aguardando primeiro bloco")
            if dg["capture_stalled"]:
                health = "CAPTURA SEM NOVOS BLOCOS — verifique dispositivo/cabo/driver. " + health
            health += (f" · {dg['callback_status']} aviso(s) do driver · {dg['queue_drops']} bloco(s) descartado(s)"
                       f" · {dg['input_overflows']} overflow(s) · {dg['input_underflows']} underflow(s)"
                       f" · {dg['capture_errors']} erro(s) de captura")
            self.diag_labels["callback"].setText(health)
            self.diag_labels["fila"].setText(f"{dg['queue_size']}/{dg['queue_capacity']} blocos · pico {dg['max_queue']}")
            self.diag_labels["clipping"].setText(f"{dg['clipped_samples']} amostra(s) em nível ≥ −0,01 dBFS, em {dg['clipped_blocks']} bloco(s)")
            self.diag_labels["dsp"].setText("Falha detectada — bypass ativado" if dg["dsp_faulted"] else f"Sem falha · {dg['processed_blocks']} bloco(s) processado(s) · {dg['processing_errors']} erro(s)")
            self.diag_labels["tempo_dsp"].setText(f"Último bloco {dg['last_processing_ms']:.2f} ms · pico {dg['max_processing_ms']:.2f} ms")
            self.diag_labels["clip_saida"].setText(f"{dg['output_clip_samples']} amostra(s) acima de 0 dBFS antes da proteção")
            self.diag_labels["ffmpeg"].setText(("Disponível" if dg["ffmpeg_available"] else "Não encontrado") +
                                                f" · {dg['encoder_processes']}/{dg['running_destinations']} encoder(s) ativo(s)")
            if dg["capture_stalled"] or (age is not None and age > 2.0):
                self.diag_labels["callback"].setStyleSheet(f"color:{t['bad']}")
            elif dg["queue_drops"] or dg["callback_status"]:
                self.diag_labels["callback"].setStyleSheet(f"color:{t['warn']}")
            else:
                self.diag_labels["callback"].setStyleSheet("")
        else:
            for lb in self.diag_labels.values():
                lb.setText("Captura não iniciada")
                lb.setStyleSheet("")
            self.diag_labels["ffmpeg"].setText("Disponível" if dg["ffmpeg_available"] else "Não encontrado")
        # histórico: só reconstrói quando mudou (mantém a rolagem)
        n_ev = len(d.events) if d else 0
        if force or self._ev_shown != (c["id"], n_ev):
            self._ev_shown = (c["id"], n_ev)
            ev = list(reversed(d.events)) if d else []
            self.ev_tbl.setRowCount(len(ev))
            colors = {"ok": t["good"], "erro": t["bad"], "parou": t["muted"], "info": t["text"]}
            names_ = {"ok": "OK", "erro": "ERRO", "parou": "PAROU", "info": "info"}
            for r, (ts, kind, msg) in enumerate(ev):
                for col, txt in enumerate((time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(ts)), names_.get(kind, kind), msg)):
                    it = QTableWidgetItem(txt)
                    it.setForeground(QColor(colors.get(kind, t["text"])))
                    self.ev_tbl.setItem(r, col, it)

    def _export_report(self):
        path, _ = QFileDialog.getSaveFileName(self, "Exportar relatório do MGA Encoder", "Relatorio-MGA-Encoder.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f, delimiter=";")
                writer.writerow(["Data/hora", "Transmissão", "Tipo", "Evento/indicador", "Valor"])
                now = time.time()
                dg = self.engine.diagnostics()
                for key, value in dg.items():
                    writer.writerow([self._fmt_dt(now), "Sistema", "Diagnóstico", key, value])
                for dest in self.engine.dests.values():
                    for ts, kind, msg in dest.events:
                        writer.writerow([self._fmt_dt(ts), dest.cfg.get("name", dest.id), kind, msg, ""])
                    # Contador acumulado independente do histórico circular de eventos.
                    end_session = dest.stopped_at or now
                    connected_seconds = dest.connected_seconds(end_session)
                    elapsed = max(1.0, end_session - (dest.started_at or end_session))
                    uptime_pct = min(100.0, connected_seconds * 100.0 / elapsed)
                    writer.writerow([self._fmt_dt(now), dest.cfg.get("name", dest.id), "Resumo",
                                     "Estado / bytes / reconexões / tentativas",
                                     f"{dest.status} / {dest.bytes_sent} / {dest.reconnects} / {dest.attempts}"])
                    writer.writerow([self._fmt_dt(now), dest.cfg.get("name", dest.id), "Disponibilidade",
                                     "Tempo conectado / tempo de sessão / disponibilidade",
                                     f"{self._fmt_dur(connected_seconds)} / {self._fmt_dur(elapsed)} / {uptime_pct:.2f}%"])
            QMessageBox.information(self, "Relatório exportado", f"Relatório salvo em:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "Falha ao exportar", str(e))

    def _open_event_log(self):
        p = self.engine.event_log
        if p and os.path.exists(p):
            QDesktopServices.openUrl(QUrl.fromLocalFile(p))
        else:
            self._warn("Ainda não há eventos gravados.")

    # ---------------------------------------------------------------- fonte de áudio
    def _build_source_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.rb_in = QRadioButton("Entrada de áudio (microfone, linha, mesa de som, “Mixagem estéreo”, cabo virtual)")
        self.rb_out = QRadioButton("Saída do computador (captura o que está tocando nos alto-falantes/fones)")
        self.rb_in.toggled.connect(self._apply_source)
        v.addWidget(self.rb_in)
        f = QFormLayout()
        d1 = QHBoxLayout()
        self.cb_device = QComboBox()
        self.cb_device.setMinimumWidth(320)
        self.cb_device.activated.connect(lambda _: self._apply_source())
        d1.addWidget(self.cb_device, 1)
        f.addRow("Dispositivo de entrada", d1)
        v.addLayout(f)
        v.addWidget(self.rb_out)
        f2 = QFormLayout()
        self.cb_outdev = QComboBox()
        self.cb_outdev.setMinimumWidth(320)
        self.cb_outdev.activated.connect(lambda _: self._apply_source())
        f2.addRow("Saída a capturar", self.cb_outdev)
        v.addLayout(f2)
        self.lb_out_note = QLabel("Use quando não há áudio entrando, só tocando no computador (um player, o navegador, "
                                  "o programa de automação). O volume do Windows não altera o que é transmitido.")
        self.lb_out_note.setObjectName("hint")
        self.lb_out_note.setWordWrap(True)
        v.addWidget(self.lb_out_note)
        rb = QPushButton("Atualizar lista de dispositivos")
        rb.clicked.connect(lambda: self._refresh_devices(restart=True))
        v.addWidget(rb, 0, Qt.AlignLeft)
        h = QLabel("O FADER DE ENTRADA da tela principal ajusta o sinal capturado antes do processamento. "
                   "Áudio entrando alto demais ou estourando? Reduza o ganho de entrada. O FADER DE SAÍDA "
                   "controla separadamente o nível final enviado ao stream.")
        h.setObjectName("hint")
        h.setWordWrap(True)
        v.addWidget(h)
        v.addStretch()
        return w

    # ---------------------------------------------------------------- processamento
    def _build_proc_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        g1 = QGroupBox("Predefinições de áudio (processamento interno desativado)")
        l1 = QVBoxLayout(g1)
        self.cb_dsp = QComboBox()
        for name in dsp.PRESETS:
            self.cb_dsp.addItem(name)
        self.cb_dsp.activated.connect(lambda _: self._apply_dsp(user=True))
        l1.addWidget(self.cb_dsp)
        self.chk_dsp_bypass = QCheckBox("Desviar processamento (bypass)")
        self.chk_dsp_bypass.toggled.connect(self._apply_dsp_bypass)
        l1.addWidget(self.chk_dsp_bypass)
        self.lb_dsp_activity = QLabel("Redução de ganho: 0,0 dB")
        self.lb_dsp_activity.setObjectName("hint")
        l1.addWidget(self.lb_dsp_activity)
        self.lb_dsp = QLabel("")
        self.lb_dsp.setWordWrap(True)
        self.lb_dsp.setObjectName("hint")
        l1.addWidget(self.lb_dsp)
        fm_note = QLabel("Os perfis MGA usam AGC com congelamento em silêncio, crossover complementar de cinco bandas, "
                         "compressão independente com acoplamento entre bandas e limitador final lookahead. São perfis originais "
                         "para processamento digital/streaming. Para transmissão FM no ar, ainda são necessários alinhamento, "
                         "pré-ênfase, codificação estéreo/MPX e validação regulatória próprios da cadeia de FM.")
        fm_note.setWordWrap(True)
        fm_note.setObjectName("hint")
        l1.addWidget(fm_note)
        g1.hide()
        v.addWidget(g1)  # mantém os controles legados vivos para migração das configurações
        processor_info = QGroupBox("Processamento de áudio")
        processor_info_layout = QVBoxLayout(processor_info)
        processor_info_note = QLabel("O MGA Encoder carrega uma instância independente do MGA Processador VST2 em cada estação quando a DLL está disponível. O DSP interno foi retirado do caminho de áudio. O ganho de entrada, o ganho de saída e o limiter final de segurança continuam disponíveis.")
        processor_info_note.setWordWrap(True)
        processor_info_note.setObjectName("hint")
        processor_info_layout.addWidget(processor_info_note)
        v.addWidget(processor_info)

        g2 = QGroupBox("PLUGINS GLOBAIS (APENAS MONITORAMENTO)")
        l2 = QVBoxLayout(g2)
        t = QLabel("Equalizador, compressor, limiter, de-esser, exciter… Os plugins rodam num processo separado: a "
                   "janela do plugin abre sem travar o programa e, se um plugin falhar, a transmissão continua. "
                   "Ligue e desligue durante a transmissão.")
        t.setWordWrap(True)
        t.setObjectName("hint")
        l2.addWidget(t)
        self.chk_vst = QCheckBox("Ativar plugins")
        self.chk_vst.toggled.connect(lambda on: self.chain.set_master(on))
        l2.addWidget(self.chk_vst)
        self.vst_list = QListWidget()
        self.vst_list.setMinimumHeight(150)
        self.vst_list.setToolTip("Plugins de efeito carregados. Marque para ativar; dê dois cliques para abrir a janela de configuração.")
        self.vst_list.itemChanged.connect(self._vst_toggled)
        self.vst_list.itemDoubleClicked.connect(lambda *_: self._vst_edit())
        l2.addWidget(self.vst_list)
        self.lb_vst_busy = QLabel("")
        self.lb_vst_busy.setObjectName("hint")
        l2.addWidget(self.lb_vst_busy)
        self.lb_vst_state = QLabel("")
        self.lb_vst_state.setWordWrap(True)
        l2.addWidget(self.lb_vst_state)
        r1, r2 = QHBoxLayout(), QHBoxLayout()
        self.vst_btns = []
        for text, fn, row in [("Procurar plugins instalados…", self._vst_scan, r1), ("Adicionar VST2 (.dll)…", self._vst_add_file, r1),
                              ("Adicionar VST3 (pasta .vst3)…", self._vst_add_vst3_folder, r1), ("Ler uma pasta de plugins…", self._vst_scan_folder, r1),
                              ("Abrir janela de configuração do plugin", self._vst_edit, r2), ("▲", lambda: self._vst_move(-1), r2),
                              ("▼", lambda: self._vst_move(1), r2), ("Remover", self._vst_remove, r2)]:
            bt = QPushButton(text)
            bt.setMinimumHeight(32)
            bt.clicked.connect(fn)
            row.addWidget(bt)
            self.vst_btns.append(bt)
        l2.addLayout(r1)
        l2.addLayout(r2)
        w2 = QLabel("Só plugins de 64 bits funcionam. Adicione arquivos VST2 (.dll) ou pastas VST3 (.vst3) diretamente. "
                    "A opção “Ler uma pasta de plugins…” procura automaticamente nas subpastas. Dê dois cliques num plugin "
                    "da lista ou use “Abrir janela de configuração” para abrir seus controles. Os ajustes ficam salvos.")
        w2.setObjectName("hint")
        w2.setWordWrap(True)
        l2.addWidget(w2)
        v.addWidget(g2)

        v.addStretch()
        return w

    # ---------------------------------------------------------------- RDS
    def _build_rds_tab(self):
        w = QWidget()
        self.rform = f = QFormLayout(w)
        intro = QLabel("Envia a todas as transmissões o título da música que está no ar (aparece nos players, apps e "
                       "diretórios). Acentos funcionam: o programa entende UTF-8, UTF-16 e ANSI automaticamente. "
                       "Pode ser alterado a qualquer momento, com as transmissões no ar.")
        intro.setWordWrap(True)
        f.addRow(intro)
        self.cb_rds = QComboBox()
        self.cb_rds.addItem("Digitar o texto manualmente", "manual")
        self.cb_rds.addItem("Ler de um arquivo (.txt, .xml, .json)", "file")
        self.cb_rds.addItem("Ler de um endereço (URL)", "url")
        self.cb_rds.currentIndexChanged.connect(self._rds_mode_changed)
        f.addRow("Fonte do título", self.cb_rds)
        self.e_rds_file = QLineEdit()
        self.e_rds_file.setPlaceholderText(r"C:\Automacao\nowplaying.txt")
        self.e_rds_file.editingFinished.connect(self._apply_meta)
        bf = QPushButton("Procurar…")
        bf.clicked.connect(self._rds_pick_file)
        self.row_file = QWidget()
        hl = QHBoxLayout(self.row_file)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.addWidget(self.e_rds_file, 1)
        hl.addWidget(bf)
        f.addRow("Arquivo", self.row_file)
        self.e_rds_url = QLineEdit()
        self.e_rds_url.setPlaceholderText("http://servidor/nowplaying.txt")
        self.e_rds_url.editingFinished.connect(self._apply_meta)
        f.addRow("Endereço", self.e_rds_url)
        self.cb_prog = QComboBox()
        for name, *_ in rds.PROGRAMS:
            self.cb_prog.addItem(name)
        self.cb_prog.activated.connect(self._rds_program_chosen)
        f.addRow("Programa de automação", self.cb_prog)
        self.lb_prog_hint = QLabel("")
        self.lb_prog_hint.setObjectName("hint")
        self.lb_prog_hint.setWordWrap(True)
        f.addRow(self.lb_prog_hint)
        self.cb_rfmt = QComboBox()
        for t, d in rds.FORMATS:
            self.cb_rfmt.addItem(t, d)
        self.cb_rfmt.activated.connect(self._rds_format_edited)
        f.addRow("Formato do conteúdo", self.cb_rfmt)
        self.e_rds_tpl = QLineEdit()
        self.e_rds_tpl.editingFinished.connect(self._apply_meta)
        f.addRow("Modelo (opcional)", self.e_rds_tpl)
        self.e_rds_sep = QLineEdit()
        self.e_rds_sep.setMaximumWidth(80)
        self.e_rds_sep.setPlaceholderText("~")
        self.e_rds_sep.editingFinished.connect(self._apply_meta)
        f.addRow("Separador de colunas", self.e_rds_sep)
        self.sp_rds_int = QSpinBox()
        self.sp_rds_int.setRange(2, 300)
        self.sp_rds_int.setSuffix(" s")
        self.sp_rds_int.valueChanged.connect(self._apply_meta)
        f.addRow("Verificar a cada", self.sp_rds_int)
        self.e_rds_fb = QLineEdit()
        self.e_rds_fb.setPlaceholderText("opcional – usado quando a fonte estiver vazia (ex.: nome da rádio)")
        self.e_rds_fb.editingFinished.connect(self._apply_meta)
        f.addRow("Texto padrão", self.e_rds_fb)
        self.lb_rds_prev = QLabel("")
        self.lb_rds_prev.setWordWrap(True)
        bt = QPushButton("Testar leitura agora")
        bt.clicked.connect(self._rds_test)
        f.addRow(bt, self.lb_rds_prev)
        h = QLabel("Se a fonte tiver duas linhas (Artista / Música), elas são unidas como “Artista - Música”. "
                   "O título só é reenviado quando muda.")
        h.setObjectName("hint")
        h.setWordWrap(True)
        f.addRow(h)
        return w

    _TPL_HINT = {
        "auto": "opcional – só se o título não for achado. Ex.: {TRACK[ARTIST]} - {TRACK[TITLE]}",
        "xml": "XML: {TRACK[ARTIST]} - {TRACK[TITLE]}  ou  {Nó\\Subnó}  (vazio = detecta)",
        "json": "JSON: {now_playing.song.artist} - {now_playing.song.title}  (vazio = detecta)",
        "columns": "Colunas: {2} - {3}  (vazio = junta todas)",
        "lines": "Linhas: {1} - {2} || {3}   ( || = alternativa se o anterior estiver vazio )",
        "text": "",
    }

    def _rds_mode_changed(self, *_):
        m = self.cb_rds.currentData()
        ext = m != "manual"
        fmt = self.cb_rfmt.currentData()
        for wdg in (self.cb_prog, self.lb_prog_hint, self.cb_rfmt, self.sp_rds_int):
            self.rform.setRowVisible(wdg, ext)
        self.rform.setRowVisible(self.row_file, m == "file")
        self.rform.setRowVisible(self.e_rds_url, m == "url")
        self.rform.setRowVisible(self.e_rds_tpl, ext and fmt != "text")
        self.rform.setRowVisible(self.e_rds_sep, ext and fmt == "columns")
        self.e_rds_tpl.setPlaceholderText(self._TPL_HINT.get(fmt, ""))
        self.e_now.setReadOnly(ext)
        self.btn_title.setEnabled(not ext)
        self._apply_meta()

    def _rds_program_chosen(self, idx):
        _, fmt, tpl, hint = rds.PROGRAMS[idx]
        if fmt != "keep":
            self.cb_rfmt.setCurrentIndex(max(0, self.cb_rfmt.findData(fmt)))
            self.e_rds_tpl.setText(tpl)
        self.lb_prog_hint.setText(hint + ("  (menus podem variar conforme a versão)"
                                          if idx not in (0, len(rds.PROGRAMS) - 1) else ""))

    def _rds_format_edited(self, *_):
        self.cb_prog.setCurrentIndex(len(rds.PROGRAMS) - 1)
        self.lb_prog_hint.setText(rds.PROGRAMS[-1][3])

    def _rds_pick_file(self):
        p, _ = QFileDialog.getOpenFileName(self, "Escolher arquivo", "",
                                           "Texto, XML ou JSON (*.txt *.xml *.json *.csv *.log *.html);;Todos (*)")
        if p:
            self.e_rds_file.setText(p)
            self._apply_meta()

    def _meta_dict(self):
        return {"mode": self.cb_rds.currentData(), "file": self.e_rds_file.text().strip(),
                "url": self.e_rds_url.text().strip(), "format": self.cb_rfmt.currentData(),
                "template": self.e_rds_tpl.text().strip(), "separator": self.e_rds_sep.text() or "~",
                "interval": self.sp_rds_int.value(), "fallback": self.e_rds_fb.text(),
                "manual": self.engine.meta_cfg.get("manual", "")}

    def _apply_meta(self, *_):
        if self._loading:
            return
        self.engine.meta_cfg = self._meta_dict()
        self.engine.refresh_meta()

    def _rds_test(self):
        c = self._meta_dict()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            c["manual"] = self.e_now.text()
            txt = rds.fetch(c)
            self.lb_rds_prev.setText(f"Lido: “{txt}”" if txt else "A fonte está vazia.")
        except Exception as ex:
            self.lb_rds_prev.setText(f"Erro: {ex}")
        finally:
            QApplication.restoreOverrideCursor()

    # ---------------------------------------------------------------- alertas
    SMTP_SEC = (("SSL (porta 465)", "ssl"), ("STARTTLS (porta 587)", "starttls"), ("Nenhuma (não recomendado)", "none"))

    def _build_alerts_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        top = QGroupBox("Quando avisar")
        f = QFormLayout(top)
        self.chk_al_on = QCheckBox("Ativar os avisos")
        self.sp_al_grace = QSpinBox()
        self.sp_al_grace.setRange(5, 600)
        self.sp_al_grace.setSuffix(" s")
        self.chk_al_rec = QCheckBox("Avisar também quando a transmissão voltar ao ar")
        self.sp_al_rep = QSpinBox()
        self.sp_al_rep.setRange(0, 240)
        self.sp_al_rep.setSuffix(" min   (0 = não repetir)")
        self.sp_al_sil = QSpinBox()
        self.sp_al_sil.setRange(0, 120)
        self.sp_al_sil.setSuffix(" min   (0 = desligado)")
        self.chk_al_tray = QCheckBox("Mostrar um aviso na tela do Windows (balão ao lado do relógio)")
        f.addRow(self.chk_al_on)
        f.addRow("Avisar se ficar fora do ar por", self.sp_al_grace)
        f.addRow(self.chk_al_rec)
        f.addRow("Repetir o lembrete a cada", self.sp_al_rep)
        f.addRow("Avisar se ficar sem áudio por", self.sp_al_sil)
        f.addRow(self.chk_al_tray)
        h = QLabel("Se você parar a transmissão manualmente, nenhum aviso é enviado. O aviso só sai se a transmissão "
                   "iniciada ficar sem conexão com o servidor além do tempo escolhido.")
        h.setObjectName("hint")
        h.setWordWrap(True)
        f.addRow(h)
        v.addWidget(top)

        mail = QGroupBox("Avisar por e-mail")
        fm = QFormLayout(mail)
        self.chk_al_mail = QCheckBox("Enviar e-mail")
        self.cb_smtp = QComboBox()
        for name, *_ in alerts.SMTP_PRESETS:
            self.cb_smtp.addItem(name)
        self.cb_smtp.activated.connect(self._smtp_preset)
        self.e_smtp_host = QLineEdit()
        self.sp_smtp_port = QSpinBox()
        self.sp_smtp_port.setRange(1, 65535)
        self.cb_smtp_sec = QComboBox()
        for t, d in self.SMTP_SEC:
            self.cb_smtp_sec.addItem(t, d)
        self.e_smtp_user = QLineEdit()
        self.e_smtp_user.setPlaceholderText("normalmente o seu e-mail")
        self.e_smtp_pass = QLineEdit()
        self.e_smtp_pass.setEchoMode(QLineEdit.Password)
        self.e_mail_from = QLineEdit()
        self.e_mail_from.setPlaceholderText("opcional – se vazio usa o usuário")
        self.e_mail_to = QLineEdit()
        self.e_mail_to.setPlaceholderText("quem vai receber; separe vários com vírgula")
        for label, wd in (("", self.chk_al_mail), ("Provedor", self.cb_smtp), ("Servidor (SMTP)", self.e_smtp_host),
                          ("Porta", self.sp_smtp_port), ("Segurança", self.cb_smtp_sec), ("Usuário", self.e_smtp_user),
                          ("Senha", self.e_smtp_pass), ("De", self.e_mail_from), ("Para", self.e_mail_to)):
            fm.addRow(label, wd) if label else fm.addRow(wd)
        hm = QLabel("No Gmail é preciso criar uma “senha de app” na sua conta Google e usá-la aqui (a senha normal não "
                    "funciona). A senha fica guardada protegida pelo Windows, só para o seu usuário neste computador.")
        hm.setObjectName("hint")
        hm.setWordWrap(True)
        fm.addRow(hm)
        v.addWidget(mail)

        tg = QGroupBox("Avisar pelo Telegram (opcional)")
        ft = QFormLayout(tg)
        self.chk_al_tg = QCheckBox("Enviar mensagem no Telegram")
        self.e_tg_token = QLineEdit()
        self.e_tg_token.setEchoMode(QLineEdit.Password)
        self.e_tg_token.setPlaceholderText("token do seu bot (criado com o @BotFather)")
        self.e_tg_chat = QLineEdit()
        self.e_tg_chat.setPlaceholderText("ID do chat que vai receber")
        ft.addRow(self.chk_al_tg)
        ft.addRow("Token do bot", self.e_tg_token)
        ft.addRow("ID do chat", self.e_tg_chat)
        v.addWidget(tg)

        row = QHBoxLayout()
        bt = QPushButton("Enviar aviso de teste")
        bt.clicked.connect(self._alerts_test)
        row.addWidget(bt)
        row.addStretch()
        v.addLayout(row)
        self.lb_al_res = QLabel("")
        self.lb_al_res.setWordWrap(True)
        v.addWidget(self.lb_al_res)
        v.addStretch()
        for wdg, sig in ((self.chk_al_on, "toggled"), (self.chk_al_rec, "toggled"), (self.chk_al_tray, "toggled"),
                         (self.chk_al_mail, "toggled"), (self.chk_al_tg, "toggled"), (self.sp_al_grace, "valueChanged"),
                         (self.sp_al_rep, "valueChanged"), (self.sp_al_sil, "valueChanged"), (self.sp_smtp_port, "valueChanged"),
                         (self.cb_smtp_sec, "currentIndexChanged"), (self.e_smtp_host, "textChanged"),
                         (self.e_smtp_user, "textChanged"), (self.e_smtp_pass, "textChanged"), (self.e_mail_from, "textChanged"),
                         (self.e_mail_to, "textChanged"), (self.e_tg_token, "textChanged"), (self.e_tg_chat, "textChanged")):
            getattr(wdg, sig).connect(self._read_alerts)
        return w

    def _smtp_preset(self, idx):
        _name, host, port, sec = alerts.SMTP_PRESETS[idx]
        if host:
            self.e_smtp_host.setText(host)
        self.sp_smtp_port.setValue(port)
        self.cb_smtp_sec.setCurrentIndex(max(0, self.cb_smtp_sec.findData(sec)))
        self._read_alerts()

    def _read_alerts(self, *_):
        if self._loading:
            return
        self.cfg.update(
            alerts_enabled=self.chk_al_on.isChecked(), alert_grace_s=self.sp_al_grace.value(),
            alert_recovered=self.chk_al_rec.isChecked(), alert_repeat_min=self.sp_al_rep.value(),
            alert_silence_min=self.sp_al_sil.value(), alert_tray=self.chk_al_tray.isChecked(),
            alert_email=self.chk_al_mail.isChecked(), smtp_provider=self.cb_smtp.currentText(),
            smtp_host=self.e_smtp_host.text().strip(), smtp_port=self.sp_smtp_port.value(),
            smtp_security=self.cb_smtp_sec.currentData(), smtp_user=self.e_smtp_user.text().strip(),
            smtp_pass=self.e_smtp_pass.text(), mail_from=self.e_mail_from.text().strip(), mail_to=self.e_mail_to.text().strip(),
            alert_tg=self.chk_al_tg.isChecked(), tg_token=self.e_tg_token.text().strip(), tg_chat=self.e_tg_chat.text().strip())

    def _write_alerts(self):
        c = self.cfg
        self.chk_al_on.setChecked(bool(c["alerts_enabled"]))
        self.sp_al_grace.setValue(int(c["alert_grace_s"]))
        self.chk_al_rec.setChecked(bool(c["alert_recovered"]))
        self.sp_al_rep.setValue(int(c["alert_repeat_min"]))
        self.sp_al_sil.setValue(int(c["alert_silence_min"]))
        self.chk_al_tray.setChecked(bool(c["alert_tray"]))
        self.chk_al_mail.setChecked(bool(c["alert_email"]))
        self.cb_smtp.setCurrentIndex(max(0, self.cb_smtp.findText(c["smtp_provider"])))
        self.e_smtp_host.setText(c["smtp_host"])
        self.sp_smtp_port.setValue(int(c["smtp_port"]))
        self.cb_smtp_sec.setCurrentIndex(max(0, self.cb_smtp_sec.findData(c["smtp_security"])))
        self.e_smtp_user.setText(c["smtp_user"])
        self.e_smtp_pass.setText(c["smtp_pass"])
        self.e_mail_from.setText(c["mail_from"])
        self.e_mail_to.setText(c["mail_to"])
        self.chk_al_tg.setChecked(bool(c["alert_tg"]))
        self.e_tg_token.setText(c["tg_token"])
        self.e_tg_chat.setText(c["tg_chat"])

    def _alerts_test(self):
        self._read_alerts()
        self.lb_al_res.setText("Enviando o aviso de teste…")

        def done(res):
            if isinstance(res, Exception):
                return self.lb_al_res.setText(f"Erro: {res}")
            if not res:
                return self.lb_al_res.setText("Nenhum canal ligado. Marque “Enviar e-mail” e/ou “Telegram”.")
            ok = [f"<span style='color:{self.theme['good']}'>✔ {k}: {v[1]}</span>" if v[0] else
                  f"<span style='color:{self.theme['bad']}'>✘ {k}: {v[1]}</span>" for k, v in res.items()]
            self.lb_al_res.setText("<br>".join(ok))
        self._run_bg(self.alerts.test, done)

    # ---------------------------------------------------------------- sobre
    def _build_about_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        t = QLabel(f"<h2>MGA Encoder {__version__}</h2>Desenvolvido por <b>{AUTHOR}</b>.<br><br>"
                   "Programa de <b>uso livre</b>: você pode instalar, usar, copiar e compartilhar gratuitamente.")
        t.setWordWrap(True)
        v.addWidget(t)
        box = QGroupBox("Componentes de terceiros usados neste programa")
        bl = QVBoxLayout(box)
        c = QLabel("• <b>FFmpeg</b> — codificação de áudio (ffmpeg.org)<br>"
                   "• <b>pedalboard</b> (Spotify) — efeitos de áudio e plugins VST3 (licença GPL-3.0)<br>"
                   "• <b>Qt / PySide6</b> — interface (licença LGPL)<br>"
                   "• <b>sounddevice / PortAudio</b> — captura de áudio<br>"
                   "• <b>PyAudioWPatch</b> — captura da saída (alto-falantes), quando disponível<br>"
                   "• <b>NumPy</b> — cálculo de áudio<br><br>"
                   "Plugins VST/VST2/VST3 são marcas e propriedade de seus respectivos donos. As predefinições de áudio "
                   "são inspiradas em estilos conhecidos de processadores, mas não são cópias desses produtos.")
        c.setWordWrap(True)
        c.setObjectName("hint")
        bl.addWidget(c)
        v.addWidget(box)
        f = QLabel("Os eventos e as configurações ficam em %APPDATA%\\MGAEncoder.")
        f.setObjectName("hint")
        v.addWidget(f)
        v.addStretch()
        return w

    # ---------------------------------------------------------------- opções
    def _build_options_tab(self):
        w = QWidget()
        root = QVBoxLayout(w)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        automatic = QGroupBox("Inicialização automática")
        auto_layout = QVBoxLayout(automatic)
        auto_layout.setContentsMargins(14, 18, 14, 12)
        auto_layout.setSpacing(8)
        self.chk_win = QCheckBox("Iniciar o MGA Encoder junto com o Windows (obrigatório para recuperação)")
        self.chk_win.setEnabled(False)
        self.chk_win.setToolTip("A inicialização automática é mantida ativa para permitir a recuperação após reinicializações inesperadas.")
        self.chk_min = QCheckBox("Ao iniciar com o Windows, abrir minimizado na bandeja")
        self.chk_tray = QCheckBox("Ao minimizar, enviar o programa para a bandeja do sistema")
        self.chk_win.toggled.connect(self._apply_startup)
        self.chk_min.toggled.connect(self._apply_startup)
        self.chk_tray.toggled.connect(self._apply_tray_option)
        for cb in (self.chk_win, self.chk_min, self.chk_tray):
            cb.setMinimumHeight(27)
            cb.setCursor(Qt.PointingHandCursor)
            auto_layout.addWidget(cb)
        auto_note = QLabel("A inicialização é configurada somente para a conta atual do Windows.")
        auto_note.setObjectName("hint")
        auto_note.setWordWrap(True)
        auto_layout.addWidget(auto_note)
        root.addWidget(automatic)

        connection = QGroupBox("Comportamento das transmissões")
        conn_layout = QVBoxLayout(connection)
        conn_layout.setContentsMargins(14, 18, 14, 12)
        conn_layout.setSpacing(7)
        self.chk_open = QCheckBox("Iniciar automaticamente as estações habilitadas ao abrir o MGA Encoder")
        self.chk_auto = QCheckBox("Iniciar estações automaticamente ao detectar sinal de áudio")
        self.chk_light = QCheckBox("Modo leve: atualizar a interface com menor frequência")
        for cb in (self.chk_open, self.chk_auto, self.chk_light):
            cb.setMinimumHeight(26)
            cb.setCursor(Qt.PointingHandCursor)
            conn_layout.addWidget(cb)
        signal_box = QGroupBox("Ajustes da detecção de sinal")
        signal_form = QFormLayout(signal_box)
        self.sp_thr = QSpinBox()
        self.sp_thr.setRange(-80, -10)
        self.sp_thr.setSuffix(" dB")
        self.sp_hold = QSpinBox()
        self.sp_hold.setRange(100, 10000)
        self.sp_hold.setSingleStep(100)
        self.sp_hold.setSuffix(" ms")
        signal_form.addRow("Sensibilidade:", self.sp_thr)
        signal_form.addRow("Tempo mínimo contínuo:", self.sp_hold)
        conn_layout.addWidget(signal_box)
        auto_hint = QLabel("A detecção aguarda o nível configurado pelo tempo mínimo. Após uma parada manual, exige silêncio antes de permitir novo disparo. Cada estação precisa estar habilitada para início automático.")
        auto_hint.setObjectName("hint")
        auto_hint.setWordWrap(True)
        conn_layout.addWidget(auto_hint)
        self.chk_open.toggled.connect(self._apply_connect_on_open)
        self.chk_auto.toggled.connect(self._apply_auto)
        self.sp_thr.valueChanged.connect(self._apply_auto)
        self.sp_hold.valueChanged.connect(self._apply_auto)
        self.chk_light.toggled.connect(self._light_toggled)
        root.addWidget(connection)

        backup = QGroupBox("Manutenção e preferências")
        backup_layout = QVBoxLayout(backup)
        buttons = QHBoxLayout()
        b_backup, b_restore = QPushButton("Fazer backup das configurações"), QPushButton("Restaurar backup")
        b_backup.clicked.connect(self._backup_settings)
        b_restore.clicked.connect(self._restore_settings)
        for button in (b_backup, b_restore):
            button.setCursor(Qt.PointingHandCursor)
        buttons.addWidget(b_backup)
        buttons.addWidget(b_restore)
        backup_layout.addLayout(buttons)
        bt = QPushButton("Restaurar o tamanho padrão da janela")
        bt.setCursor(Qt.PointingHandCursor)
        bt.clicked.connect(self._reset_window)
        backup_layout.addWidget(bt)
        root.addWidget(backup)
        root.addStretch(1)
        return w

    def _apply_connect_on_open(self, enabled):
        if self._loading:
            return
        self.cfg["connect_on_open"] = bool(enabled)
        self.save()

    def _apply_tray_option(self, enabled):
        if self._loading:
            return
        self.cfg["minimize_to_tray"] = bool(enabled)
        self.save()

    def _backup_settings(self):
        self.save()
        path, _ = QFileDialog.getSaveFileName(self, "Backup das configurações", "MGAEncoder-config-backup.json", "JSON (*.json)")
        if not path:
            return
        try:
            shutil.copy2(str(self.s.path), path)
            QMessageBox.information(self, "Backup concluído", "Backup criado. Os dados sensíveis continuam protegidos pelo Windows e só poderão ser recuperados na mesma conta do Windows.")
        except Exception as e:
            QMessageBox.critical(self, "Falha no backup", str(e))

    def _restore_settings(self):
        path, _ = QFileDialog.getOpenFileName(self, "Restaurar configurações", "", "JSON (*.json)")
        if not path:
            return
        if QMessageBox.question(self, "Restaurar backup", "As configurações atuais serão substituídas. O programa precisará ser reiniciado. Deseja continuar?") != QMessageBox.Yes:
            return
        try:
            import json
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict) or "current" not in data:
                raise ValueError("Arquivo de backup MGA inválido.")
            shutil.copy2(path, str(self.s.path))
            QMessageBox.information(self, "Backup restaurado", "Backup restaurado. Feche e abra novamente o MGA Encoder para carregar as configurações.")
        except Exception as e:
            QMessageBox.critical(self, "Falha ao restaurar", str(e))

    def _build_tray(self):
        self.tray = QSystemTrayIcon(make_icon(False), self)
        m = QMenu()
        a_open = QAction("Abrir", self)
        a_open.triggered.connect(self._show_window)
        a_start = QAction("Iniciar todas", self)
        a_start.triggered.connect(lambda: self.start_all(auto=False))
        a_stop = QAction("Parar todas", self)
        a_stop.triggered.connect(self.stop_all)
        a_quit = QAction("Sair", self)
        a_quit.triggered.connect(self.quit_app)
        for a in (a_open, a_start, a_stop):
            m.addAction(a)
        m.addSeparator()
        m.addAction(a_quit)
        self._tray_menu = m
        self.tray.setContextMenu(m)
        self.tray.activated.connect(lambda r: self._show_window() if r == QSystemTrayIcon.Trigger else None)
        self.tray.setToolTip("MGA Encoder")
        self.tray.show()
        self.setWindowIcon(make_icon(False))

    # ================================================================ config <-> UI
    def write_ui(self):
        c, self._loading = self.cfg, True
        if sys.platform == "win32":                      # recuperação exige inicialização automática
            on, minimized = get_windows_startup()
            c["start_with_windows"] = True
            if on:
                c["start_minimized"] = minimized
        self.cb_theme.setCurrentIndex(max(0, self.cb_theme.findText(c.get("theme") or themes.DEFAULT_THEME)))
        self.rb_out.setChecked(c["input_source"] == "output")
        self.rb_in.setChecked(c["input_source"] != "output")
        self._refresh_devices(restart=False)
        self.sp_gain.setValue(float(c["input_gain_db"]))
        self.sp_output_gain.setValue(float(c.get("output_gain_db", 0)))
        i = self.cb_dsp.findText(c["dsp_preset"])
        self.cb_dsp.setCurrentIndex(max(0, i))
        self.chk_dsp_bypass.setChecked(bool(c.get("dsp_bypass", False)))
        self.chk_auto.setChecked(bool(c["auto_start_on_signal"]))
        self.sp_thr.setValue(int(c["signal_threshold_db"]))
        self.sp_hold.setValue(int(c["signal_hold_ms"]))
        self.chk_win.setChecked(True if sys.platform == "win32" else bool(c["start_with_windows"]))
        self.chk_min.setChecked(bool(c["start_minimized"]))
        self.chk_tray.setChecked(bool(c["minimize_to_tray"]))
        if c.get("light_mode") is None:                         # automático: computadores com poucos núcleos usam o modo leve
            c["light_mode"] = (os.cpu_count() or 2) <= 2
        self.chk_light.setChecked(bool(c["light_mode"]))
        self.chk_open.setChecked(bool(c["connect_on_open"]))
        self.chk_vst.setChecked(bool(c["vst_enabled"]))
        self._write_alerts()
        self._loading = False
        self._apply_auto()

    def read_ui(self):
        self._read_alerts()
        c = self.cfg
        c.update(
            theme=self.cb_theme.currentText(),
            input_source="output" if self.rb_out.isChecked() else "input",
            input_device=self.cb_device.currentText(), output_device=self.cb_outdev.currentText(),
            input_gain_db=self.sp_gain.value(), output_gain_db=self.sp_output_gain.value(), dsp_preset=self.cb_dsp.currentText(),
            dsp_bypass=self.chk_dsp_bypass.isChecked(),
            auto_start_on_signal=self.chk_auto.isChecked(), signal_threshold_db=self.sp_thr.value(),
            signal_hold_ms=self.sp_hold.value(), start_with_windows=self.chk_win.isChecked(),
            start_minimized=self.chk_min.isChecked(), minimize_to_tray=self.chk_tray.isChecked(),
            connect_on_open=self.chk_open.isChecked(), light_mode=self.chk_light.isChecked(), vst_enabled=self.chk_vst.isChecked(),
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
        name = self.cb_dsp.currentText()
        # Limpa overrides paramétricos legados: os perfis internos passam a controlar o timbre.
        self.engine.proc._eq_override = None
        self.engine.proc._deesser_override = None
        self.engine.proc.set_preset(name)
        self.engine.proc.set_gain_db(self.sp_gain.value())
        self.engine.proc.set_output_gain_db(self.sp_output_gain.value())
        self._apply_dsp_bypass()
        self.lb_dsp.setText(dsp.PRESETS.get(name, ("", []))[0])
        if user:
            self.log.appendPlainText(f"Predefinição de áudio: {name}")
            self._schedule_recovery_save()

    def _apply_dsp_bypass(self, enabled=None):
        if getattr(self, "_loading", False) or not hasattr(self, "engine"):
            return
        bypass = self.chk_dsp_bypass.isChecked() if enabled is None else bool(enabled)
        self.engine.proc.set_bypass(bypass)
        for destination in list(self.engine.dests.values()):
            try:
                destination.station_processor.set_bypass(bypass)
            except Exception:
                pass
        if hasattr(self, "lb_dsp_activity"):
            self.lb_dsp_activity.setText("Processamento desviado — limitador de segurança mantido" if bypass else "Processamento ligado · redução de ganho: 0,0 dB")
        self._schedule_recovery_save()

    def _apply_auto(self, *_):
        enabled = self.chk_auto.isChecked()
        thr = float(self.sp_thr.value())
        self.engine.auto_cfg = {"enabled": enabled, "threshold": thr,
                                "hold": self.sp_hold.value() / 1000.0}
        self.meter.threshold = thr if enabled else None
        if enabled and not self.engine.capturing:
            self._apply_source()
        elif not enabled and self.engine.capturing:
            self.engine.stop_capture()

    def _light_toggled(self, on):
        if not self._loading:
            self.cfg["light_mode"] = bool(on)
            self._apply_timer_interval()

    def _apply_startup(self, *_):
        if self._loading:
            return
        self.chk_win.setChecked(True)
        ok, err = set_windows_startup(True, self.chk_min.isChecked())
        if not ok:
            QMessageBox.warning(self, "Início com o Windows", f"Não foi possível configurar: {err}")

    # ================================================================ transmissões (lista)
    def _dests(self):
        return self.cfg["destinations"]

    def _sel_row(self):
        r = self.tbl.currentRow()
        return r if 0 <= r < len(self._dests()) else -1

    def _refresh_table(self):
        self._tbl_loading = True
        self.tbl.setRowCount(0)
        for c in self._dests():
            r = self.tbl.rowCount()
            self.tbl.insertRow(r)
            it = QTableWidgetItem(c["name"])
            it.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            it.setCheckState(Qt.Unchecked)
            self.tbl.setItem(r, 0, it)
            self.tbl.setItem(r, 1, QTableWidgetItem(""))
        self._tbl_loading = False
        self._rebuild_station_cards()
        self._update_table_cells()

    def _rebuild_station_cards(self):
        """Cartões de estação; mantém o estado expandido/recolhido por ID."""
        previous_visibility = {}
        for sid, refs in getattr(self, "_station_expand_refs", {}).items():
            try:
                previous_visibility[sid] = not refs[0].isHidden()
            except RuntimeError:
                pass
        while self.station_cards_layout.count():
            item = self.station_cards_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()
        self._station_card_refs = {}
        self._station_expand_refs = {}
        self._station_expanded_state = getattr(self, "_station_expanded_state", {})
        self._station_record_buttons = {}  # gravação interna preservada; sem comandos visíveis no cartão
        self._station_record_info = {}
        self._station_record_detail = {}
        self._station_record_open = {}
        self._station_record_stats_cache = {}
        self._station_visual_refs = {}

        if not self._dests():
            empty = QFrame()
            empty.setObjectName("emptyState")
            empty_layout = QVBoxLayout(empty)
            empty_layout.setContentsMargins(24, 20, 24, 20)
            empty_layout.setSpacing(9)
            empty.setMinimumHeight(188)
            empty.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
            empty_title = QLabel("Sua central está pronta para transmitir")
            empty_title.setObjectName("emptyStateTitle")
            empty_title.setAlignment(Qt.AlignCenter)
            empty_title.setWordWrap(True)
            empty_title.setMinimumHeight(46)
            empty_note = QLabel("Adicione uma estação para configurar a fonte de áudio, o processamento e o servidor de streaming.")
            empty_note.setObjectName("emptyStateNote")
            empty_note.setAlignment(Qt.AlignCenter)
            empty_note.setWordWrap(True)
            empty_note.setMinimumHeight(68)
            empty_note.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            empty_layout.addWidget(empty_title)
            empty_layout.addWidget(empty_note)
            self.station_cards_layout.addWidget(empty, 0, Qt.AlignHCenter | Qt.AlignTop)
            self.station_cards_layout.addStretch(1)
            return

        for cfg in self._dests():
            station_id = cfg["id"]
            card = QFrame()
            card.setObjectName("stationCard")
            station_color = QColor(cfg.get("ui_color") or "#4388d8")
            if not station_color.isValid():
                station_color = QColor("#4388d8")
            accent = station_color.name()
            t = self.theme
            card.setStyleSheet(f"""
                QFrame#stationCard {{ background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {t['card']},stop:1 {t['base']}); border:1px solid {t['border']}; border-left:5px solid {accent}; border-radius:13px; }}
                QFrame#stationCard:hover {{ border:1px solid {t['highlight']}; border-left:5px solid {accent}; }}
                QLabel#stationName {{ color:{t['big']}; font-size:18px; font-weight:700; border:0; }}
                QLabel#stationMeta {{ color:{t['hint']}; font-size:11px; border:0; }}
                QLabel#stationTech {{ color:{t['text']}; font-size:11px; font-weight:650; border:0; }}
                QLabel#stationState {{ color:{t['text']}; font-size:11px; font-weight:800; padding:5px 8px; border-radius:7px; background:{t['button']}; border:0; }}
                QLabel#stationProcessing {{ color:{t['hint']}; font-size:10px; font-weight:700; border:0; }}
                QLabel#stationMetric {{ color:{t['text']}; border:0; font-size:11px; }}
                QLabel#stationDb {{ color:{t['big']}; font-size:11px; font-weight:650; border:0; min-width:48px; }}
                QPushButton#stationAction {{ background:{t['button']}; color:{t['text']}; border:1px solid {t['border']}; border-radius:7px; padding:5px 13px; min-height:31px; font-size:11px; }}
                QPushButton#stationAction:hover {{ background:{t['highlight']}; color:{t['hl_text']}; border:1px solid {t['big']}; }}
                QPushButton#stationAction:pressed {{ background:{t['big']}; color:{t['window']}; padding-top:7px; padding-bottom:3px; }}
                QPushButton#stationStart {{ background:{t['good']}; color:#ffffff; border:1px solid {t['good']}; border-radius:7px; padding:5px 16px; min-height:34px; font-size:12px; font-weight:700; }}
                QPushButton#stationStart:hover {{ background:#35edb6; border:2px solid #baffeb; }}
                QPushButton#stationStart:pressed {{ background:#0b9e72; border:2px solid #d8fff2; padding-top:7px; padding-bottom:3px; }}
                QPushButton#stationStop {{ background:{t['bad']}; color:#ffffff; border:1px solid {t['bad']}; border-radius:7px; padding:5px 16px; min-height:34px; font-size:12px; font-weight:700; }}
                QPushButton#stationStop:hover {{ background:#ff647f; border:2px solid #ffd4dc; }}
                QPushButton#stationStop:pressed {{ background:#c92d4a; border:2px solid #ffe6eb; padding-top:7px; padding-bottom:3px; }}
                QPushButton#stationStart:disabled, QPushButton#stationStop:disabled {{ background:{t['muted']}; color:{t['window']}; }}
            """)
            outer = QVBoxLayout(card)
            outer.setContentsMargins(10, 8, 10, 8)
            outer.setSpacing(6)

            # Linha principal compacta: estado, nome, formato, iniciar/parar,
            # VU miniatura (visível apenas recolhido) e estado do processamento.
            head = QHBoxLayout(); head.setSpacing(5)
            state = QLabel("● PARADA"); state.setObjectName("stationState")
            state.setMinimumWidth(58); state.setAlignment(Qt.AlignCenter)
            head.addWidget(state)
            name = QLabel(cfg.get("name", "Estação")); name.setObjectName("stationName")
            name.setMinimumWidth(42); name.setMaximumWidth(150); name.setWordWrap(True); name.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            head.addWidget(name)
            summary = QLabel(self._fmt_text(cfg)); summary.setObjectName("stationTech")
            summary.setMinimumWidth(48); summary.setMaximumWidth(145); summary.setWordWrap(True); summary.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred); summary.setToolTip("Formato, bitrate, canais e frequência")
            head.addWidget(summary)
            processing = QLabel("PROCESSAMENTO INATIVO"); processing.setObjectName("stationProcessing")
            processing.setMinimumWidth(54); processing.setMaximumWidth(118); processing.setWordWrap(True); processing.setAlignment(Qt.AlignCenter); processing.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            bypass = QPushButton("BYPASS" if cfg.get("processing_bypass", False) else "BYPASS")
            bypass.setObjectName("stationAction")
            bypass.setCheckable(True)
            bypass.setChecked(bool(cfg.get("processing_bypass", False)))
            bypass.setMinimumWidth(66)
            bypass.setToolTip("Desvia todo o processamento desta estação (predefinições internas e plugins VST2/VST3), mantendo o áudio, o ganho de saída e o limitador de segurança.")
            bypass.setStyleSheet("QPushButton:checked{background:#b45309;color:#ffffff;border:1px solid #d97706;font-weight:800;}")
            bypass.clicked.connect(lambda checked=False, sid=station_id: self._station_processing_bypass(sid, checked))

            toggle = QPushButton("▶ Iniciar"); toggle.setObjectName("stationStart")
            toggle.setCursor(Qt.PointingHandCursor)
            toggle.setMinimumHeight(36)
            toggle.setMinimumWidth(70)
            head.addWidget(toggle)
            mini_vu = StationLedMeter(compact=True)
            mini_vu.setObjectName("stationMiniVu")
            mini_vu.setMinimumWidth(96)
            mini_vu.setMaximumWidth(150)
            mini_vu.setFixedHeight(39)
            mini_vu.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            head.addWidget(mini_vu, 1)
            head.addWidget(processing)
            head.addWidget(bypass)
            metadata = QPushButton("Config."); metadata.setObjectName("stationAction"); metadata.setToolTip("Abrir configurações técnicas desta estação")
            color_btn = QPushButton("●"); color_btn.setObjectName("stationAction")
            color_btn.setFixedWidth(32); color_btn.setToolTip("Escolher cor de identificação desta estação")
            color_btn.setStyleSheet(f"color:{accent};font-size:17px;font-weight:900;padding:2px;")
            remove = QPushButton("Remover"); remove.setObjectName("stationAction")
            remove.setMinimumWidth(58)
            expand = QPushButton("⌄"); expand.setObjectName("stationAction")
            expand.setFixedWidth(32); expand.setToolTip("Expandir/recolher detalhes da estação")
            for button in (metadata, color_btn, remove, expand): head.addWidget(button)
            outer.addLayout(head)

            # Área expandida com VU estéreo e telemetria exclusivos da estação.
            details = QWidget(); details.setObjectName("stationDetails")
            detail_layout = QVBoxLayout(details)
            detail_layout.setContentsMargins(3, 4, 3, 1); detail_layout.setSpacing(7)
            source_row = QHBoxLayout()
            source = QLabel(self._station_source_text(cfg)); source.setObjectName("stationMeta")
            source.setMinimumWidth(0); source.setWordWrap(True); source_row.addWidget(source, 1)
            detail_layout.addLayout(source_row)

            station_vu = StationLedMeter()
            station_vu.setMinimumWidth(0)
            station_vu.setFixedHeight(60)
            station_vu.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            detail_layout.addWidget(station_vu)
            # Linha inferior: telemetria à esquerda e fader de saída à direita.
            bottom = QHBoxLayout(); bottom.setSpacing(14)
            telemetry = QWidget(); telemetry_layout = QVBoxLayout(telemetry)
            telemetry_layout.setContentsMargins(0, 0, 0, 0); telemetry_layout.setSpacing(5)
            metrics = QLabel("00h 00m 00s  ·  Enviados: 0.00 MB  ·  Erros: 0  ·  Reconexões: 0  ·  Ouvintes: — (0 pico)")
            metrics.setObjectName("stationMetric"); metrics.setWordWrap(True); telemetry_layout.addWidget(metrics)
            program = QLabel("Programa  ·  Sem metadados  ·  Captura: —")
            program.setObjectName("stationMetric"); program.setWordWrap(True); telemetry_layout.addWidget(program)
            processing_detail = QLabel("Processamento: inativo")
            processing_detail.setObjectName("stationMeta"); telemetry_layout.addWidget(processing_detail)
            bottom.addWidget(telemetry, 1)

            fader_box = QWidget(); fader_box.setMinimumWidth(170); fader_box.setMaximumWidth(300); fader_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            fader_layout = QVBoxLayout(fader_box); fader_layout.setContentsMargins(4, 0, 2, 0); fader_layout.setSpacing(2)
            fader_header = QHBoxLayout()
            fader_title = QLabel("NÍVEL DE SAÍDA"); fader_title.setObjectName("stationMeta")
            fader_title.setStyleSheet("font-size:9px;font-weight:800;letter-spacing:.5px;")
            fader_value = QLabel(f"{float(cfg.get('output_gain_db', 0.0) or 0.0):+.1f} dB")
            fader_value.setObjectName("stationDb"); fader_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            fader_header.addWidget(fader_title); fader_header.addStretch(1); fader_header.addWidget(fader_value)
            fader_layout.addLayout(fader_header)
            station_fader = QSlider(Qt.Horizontal)
            station_fader.setCursor(Qt.PointingHandCursor); station_fader.setRange(-240, 120)
            station_fader.setValue(int(float(cfg.get("output_gain_db", 0.0) or 0.0) * 10))
            station_fader.setSingleStep(1); station_fader.setPageStep(10)
            station_fader.setTickPosition(QSlider.TicksBelow); station_fader.setTickInterval(60)
            station_fader.setToolTip("Nível de saída exclusivo desta estação: −24 a +12 dB. Duplo clique não altera; use o controle para ajustar.")
            station_fader.setStyleSheet(f"QSlider::groove:horizontal{{height:7px;background:{t['meter_bg']};border:1px solid {t['border']};border-radius:3px;}} QSlider::sub-page:horizontal{{background:{t['highlight']};border-radius:3px;}} QSlider::add-page:horizontal{{background:{t['button']};border-radius:3px;}} QSlider::handle:horizontal{{background:{t['big']};border:2px solid {t['highlight']};width:18px;margin:-8px 0;border-radius:4px;}}")
            station_fader.valueChanged.connect(lambda value, sid=station_id, label=fader_value: self._card_gain_changed(sid, value, label, False))
            station_fader.sliderReleased.connect(lambda sid=station_id, slider=station_fader: self._station_gain_changed(sid, slider.value() / 10.0, True))
            fader_layout.addWidget(station_fader)
            station_fader.setMinimumHeight(28)
            fader_scale = QWidget()
            fader_scale_layout = QHBoxLayout(fader_scale)
            fader_scale_layout.setContentsMargins(0, 0, 0, 0)
            fader_scale_layout.setSpacing(0)
            for mark in ("−24", "−18", "−12", "−6", "0", "+6", "+12"):
                tick_label = QLabel(mark)
                tick_label.setObjectName("stationMeta")
                tick_label.setAlignment(Qt.AlignHCenter)
                tick_label.setStyleSheet(f"font-size:8px;color:{t['hint']};")
                fader_scale_layout.addWidget(tick_label, 1)
            fader_layout.addWidget(fader_scale)
            bottom.addWidget(fader_box, 0, Qt.AlignRight | Qt.AlignVCenter)
            detail_layout.addLayout(bottom)
            expanded = self._station_expanded_state.get(station_id, previous_visibility.get(station_id, True))
            self._station_expanded_state[station_id] = bool(expanded)
            details.setVisible(expanded)
            mini_vu.setVisible(not expanded)
            outer.addWidget(details)

            toggle.clicked.connect(lambda checked=False, sid=station_id: self._card_toggle_by_id(sid))
            metadata.clicked.connect(lambda checked=False, sid=station_id: self._card_metadata_by_id(sid))
            color_btn.clicked.connect(lambda checked=False, sid=station_id: self._card_color_by_id(sid))
            remove.clicked.connect(lambda checked=False, sid=station_id: self._card_remove_by_id(sid))
            expand.clicked.connect(lambda checked=False, sid=station_id: self._toggle_station_details(sid))

            self.station_cards_layout.addWidget(card)
            self._station_card_refs[station_id] = (state, toggle, source, processing, summary)
            self._station_expand_refs[station_id] = (details, expand)
            self._station_visual_refs[station_id] = {"card":card,"color_button":color_btn,"vu_meter":station_vu,"mini_vu":mini_vu,"metrics":metrics,"program":program,"processing":processing_detail,"bypass":bypass,"fader":station_fader,"fader_value":fader_value}
        self.station_cards_layout.addStretch(1)

    def _toggle_station_details(self, station_id):
        refs = getattr(self, "_station_expand_refs", {}).get(station_id)
        if not refs:
            return
        details, button = refs
        visible = not bool(self._station_expanded_state.get(station_id, not details.isHidden()))
        details.setVisible(visible)
        self._station_expanded_state[station_id] = bool(visible)
        button.setText("⌃" if visible else "⌄")
        visual = getattr(self, "_station_visual_refs", {}).get(station_id, {})
        mini = visual.get("mini_vu")
        if mini is not None:
            mini.setVisible(not visible)

    @staticmethod
    def _station_source_text(cfg):
        mode = cfg.get("audio_source_mode", "shared")
        if mode == "input":
            value = cfg.get("audio_input_device") or "Entrada não selecionada"
            prefix = "Entrada"
        elif mode == "output":
            value = cfg.get("audio_output_device") or "Saída não selecionada"
            prefix = "Alto-falante"
        else:
            value = cfg.get("audio_input_device") or "Entrada não selecionada"
            prefix = "Entrada"
        return f"{prefix}: {value}"

    def _card_color_by_id(self, station_id):
        cfg = next((item for item in self._dests() if item.get("id") == station_id), None)
        if cfg is None:
            return
        initial = QColor(cfg.get("ui_color") or "#4388d8")
        color = QColorDialog.getColor(initial if initial.isValid() else QColor("#4388d8"), self,
                                      f"Cor da estação — {cfg.get('name', 'Estação')}")
        if not color.isValid():
            return
        cfg["ui_color"] = color.name()
        self.save()
        # Atualiza somente o cartão escolhido. Não destrói/recria os demais
        # widgets, preservando expansão, rolagem, VU e foco das outras estações.
        refs = getattr(self, "_station_visual_refs", {}).get(station_id, {})
        card = refs.get("card")
        if card is not None:
            accent = color.name()
            t = self.theme
            card.setStyleSheet(
                f"QFrame#stationCard {{ background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {t['card']},stop:1 {t['base']}); border:1px solid {t['border']}; border-left:5px solid {accent}; border-radius:13px; }}"
                f"QFrame#stationCard:hover {{ border:1px solid {t['highlight']}; border-left:5px solid {accent}; }}"
                f"QLabel#stationName {{ color:{t['big']}; font-size:18px; font-weight:700; border:0; }}"
                f"QLabel#stationMeta {{ color:{t['hint']}; font-size:11px; border:0; }}"
                f"QLabel#stationTech {{ color:{t['text']}; font-size:11px; font-weight:650; border:0; }}"
                f"QLabel#stationState {{ color:{t['text']}; font-size:11px; font-weight:800; padding:5px 8px; border-radius:7px; background:{t['button']}; border:0; }}"
                f"QLabel#stationProcessing {{ color:{t['hint']}; font-size:10px; font-weight:700; border:0; }}"
                f"QLabel#stationMetric {{ color:{t['text']}; border:0; font-size:11px; }}"
                f"QLabel#stationDb {{ color:{t['big']}; font-size:11px; font-weight:650; border:0; min-width:48px; }}"
                f"QPushButton#stationAction {{ background:{t['button']}; color:{t['text']}; border:1px solid {t['border']}; border-radius:7px; padding:5px 13px; min-height:31px; font-size:11px; }}"
                f"QPushButton#stationAction:hover {{ background:{t['highlight']}; color:{t['hl_text']}; border:1px solid {t['big']}; }}"
                f"QPushButton#stationAction:pressed {{ background:{t['big']}; color:{t['window']}; padding-top:7px; padding-bottom:3px; }}"
                f"QPushButton#stationStart {{ background:{t['good']}; color:#FFFFFF; border:1px solid {t['good']}; border-radius:7px; padding:5px 16px; min-height:34px; font-size:12px; font-weight:700; }}"
                f"QPushButton#stationStart:hover {{ background:#35edb6; border:2px solid #baffeb; }}"
                f"QPushButton#stationStart:pressed {{ background:#0b9e72; border:2px solid #d8fff2; padding-top:7px; padding-bottom:3px; }}"
                f"QPushButton#stationStop {{ background:{t['bad']}; color:#FFFFFF; border:1px solid {t['bad']}; border-radius:7px; padding:5px 16px; min-height:34px; font-size:12px; font-weight:700; }}"
                f"QPushButton#stationStop:hover {{ background:#ff647f; border:2px solid #ffd4dc; }}"
                f"QPushButton#stationStop:pressed {{ background:#c92d4a; border:2px solid #ffe6eb; padding-top:7px; padding-bottom:3px; }}"
            )
        color_button = refs.get("color_button")
        if color_button is not None:
            color_button.setStyleSheet(f"color:{color.name()};font-size:17px;font-weight:900;padding:2px;")
        self._update_table_cells()

    def _card_gain_changed(self, station_id, value, label, persist=False):
        gain_db = float(value) / 10.0
        label.setText(f"{gain_db:+.1f} dB")
        self._station_gain_changed(station_id, gain_db, persist)

    def _animate_station_action(self, station_id, running):
        refs = getattr(self, "_station_card_refs", {}).get(station_id)
        if not refs:
            return
        button = refs[1]
        color = self.theme["good"] if running else self.theme["bad"]
        button.setStyleSheet(
            f"QPushButton#{button.objectName()}{{background:{color};color:#fff;border:2px solid #fff;"
            "border-radius:7px;padding:5px 16px;min-height:34px;font-size:12px;font-weight:800;}"
        )
        QTimer.singleShot(650, lambda sid=station_id, running=running: self._restore_station_action_style(sid, running))

    def _restore_station_action_style(self, station_id, running):
        refs = getattr(self, "_station_card_refs", {}).get(station_id)
        if not refs:
            return
        button = refs[1]
        t = self.theme
        current = self.engine.dests.get(station_id)
        running = bool(current and current.running)
        if running:
            button.setObjectName("stationStop")
            button.setText("■ Parar")
            color = t["bad"]
        else:
            button.setObjectName("stationStart")
            button.setText("▶ Iniciar")
            color = t["good"]
        button.setStyleSheet(
            f"QPushButton#{button.objectName()}{{background:{color};color:#fff;border:1px solid rgba(255,255,255,35);"
            "border-radius:7px;padding:5px 16px;min-height:34px;font-size:12px;font-weight:800;}"
        )

    def _station_processing_bypass(self, station_id, enabled):
        cfg = next((item for item in self._dests() if item.get("id") == station_id), None)
        if cfg is None:
            return
        cfg["processing_bypass"] = bool(enabled)
        destination = self.engine.dests.get(station_id)
        if destination is not None:
            destination.set_processing_bypass(enabled)
        self.save()
        self._update_table_cells()
        self._log_line("[{}] BYPASS geral do processamento {}.".format(
            cfg.get("name", "Estação"), "ativado" if enabled else "desativado"))

    def _card_toggle_by_id(self, station_id):
        cfg = next((item for item in self._dests() if item.get("id") == station_id), None)
        if not cfg:
            return
        d = self.engine.dests.get(station_id)
        if d and d.running:
            self.engine.stop_dest(station_id)
            self._forget_resume_destination(station_id)
            self._animate_station_action(station_id, False)
        else:
            self._start_dest(cfg)
            self._animate_station_action(station_id, True)
        self._update_table_cells()

    def _card_edit_by_id(self, station_id):
        # Resolver novamente pelo ID evita editar a estação errada caso a lista
        # tenha sido reordenada enquanto o cartão estava aberto.
        if any(item.get("id") == station_id for item in self._dests()):
            self._edit_dest(station_id=station_id)

    def _card_metadata_by_id(self, station_id):
        row = next((i for i, item in enumerate(self._dests()) if item.get("id") == station_id), -1)
        if row >= 0:
            self._edit_dest(row=row, tab_index=5)

    def _card_record_by_id(self, station_id):
        d = self.engine.dests.get(station_id)
        cfg = next((item for item in self._dests() if item.get("id") == station_id), None)
        if not cfg or not d:
            return
        if d.recording_path:
            path = d.stop_recording()
            self._log_line(f"[{cfg.get('name', 'Estação')}] Gravação WAV finalizada: {path}")
        else:
            if not d.running:
                self._warn("Inicie esta estação antes de começar a gravação.")
                return
            safe_name = "".join(ch if ch.isalnum() or ch in "-_ " else "_" for ch in cfg.get("name", "Estação")).strip() or "Estacao"
            default = os.path.join(os.path.expanduser("~"), f"{safe_name}_{time.strftime('%Y%m%d_%H%M%S')}.wav")
            path, _ = QFileDialog.getSaveFileName(self, "Gravar áudio da estação", default, "Áudio WAV (*.wav)")
            if not path:
                return
            if not path.lower().endswith(".wav"):
                path += ".wav"
            try:
                d.start_recording(path)
            except Exception as exc:
                self._warn(f"Não foi possível iniciar a gravação: {exc}")
                return
            self._log_line(f"[{cfg.get('name', 'Estação')}] Gravação WAV iniciada: {path}")
        self._update_table_cells()

    def _open_recording_folder(self, station_id):
        """Abre a pasta do arquivo WAV da estação selecionada."""
        d = self.engine.dests.get(station_id)
        path = getattr(d, "recording_path", None) if d else None
        if not path:
            cached = getattr(self, "_station_record_stats_cache", {}).get(station_id, {})
            path = cached.get("path")
        if not path:
            self._warn("Não há um arquivo de gravação ativo para esta estação.")
            return
        folder = os.path.dirname(os.path.abspath(path)) or os.getcwd()
        if not os.path.isdir(folder):
            self._warn("A pasta de gravação não está disponível.")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(folder)):
            self._warn("O Windows não conseguiu abrir a pasta de gravação.")

    def _card_duplicate_by_id(self, station_id):
        row = next((i for i, item in enumerate(self._dests()) if item.get("id") == station_id), -1)
        if row < 0:
            return
        # A cópia precisa ser profunda: EQ, alertas e demais opções aninhadas
        # não podem continuar compartilhadas com a estação original.
        cfg = copy.deepcopy(self._dests()[row])
        cfg.update(id=new_destination()["id"], name=cfg.get("name", "Estação") + " (cópia)", peak=0)
        self._dests().insert(row + 1, cfg)
        self.s.save()
        self._refresh_table()
        self._log_line(f"[{cfg['name']}] Estação duplicada. Revise servidor, fonte e credenciais antes de iniciar.")

    def _card_remove_by_id(self, station_id):
        row = next((i for i, item in enumerate(self._dests()) if item.get("id") == station_id), -1)
        if row < 0:
            return
        cfg = self._dests()[row]
        station_name = cfg.get("name", "Estação")
        answer = QMessageBox.question(
            self, "Remover estação",
            f"Remover a estação “{station_name}”? A transmissão será parada, se estiver no ar. Esta ação não pode ser desfeita."
        )
        if answer != QMessageBox.Yes:
            return

        # Atualiza a lista persistida primeiro. Se o disco impedir a gravação,
        # mantém a estação no painel e informa o motivo, sem remoção fantasma.
        previous = list(self._dests())
        resume_ids = set(self.cfg.get("resume_destination_ids", []) or [])
        resume_ids.discard(station_id)
        self.cfg["resume_destination_ids"] = sorted(resume_ids)
        self.cfg["resume_on_launch"] = bool(resume_ids)
        del self._dests()[row]
        if not self.s.save():
            self.cfg["destinations"] = previous
            self._refresh_table()
            QMessageBox.critical(self, "Não foi possível remover", self._settings_save_error())
            return
        self.engine.remove_dest(station_id)
        self._refresh_table()
        self._log_line(f"[{station_name}] Estação removida.")

    def _card_toggle(self, row):
        if not 0 <= row < len(self._dests()): return
        cfg=self._dests()[row]; d=self.engine.dests.get(cfg['id'])
        if d and d.running:
            self.engine.stop_dest(cfg['id'])
            self._forget_resume_destination(cfg['id'])
        else: self._start_dest(cfg)
        self._update_table_cells()

    def _card_edit(self, row):
        if 0 <= row < len(self._dests()):
            self.tbl.selectRow(row); self._edit_dest()

    @staticmethod
    def _srv_text(c):
        s = f"{SERVER_SHORT.get(c['server_type'], c['server_type'])} · {c['host']}:{c['port']}"
        return s + (c["mount"] if c["server_type"] in ("icecast", "radioboss_cloud", "internal") else "")

    @staticmethod
    def _fmt_text(c):
        rate = int(c.get("samplerate", 44100))
        return (f"{FORMAT_SHORT.get(c['format'], c['format'])} {c['bitrate']} kbps "
                f"{'mono' if c['channels'] == 1 else 'estéreo'} · {rate / 1000:.1f} kHz")

    def _update_table_cells(self):
        self._tbl_loading = True
        for r, c in enumerate(self._dests()):
            if r >= self.tbl.rowCount():
                break
            d = self.engine.dests.get(c["id"])
            running = bool(d and d.running)
            want = Qt.Checked if running else Qt.Unchecked
            if self.tbl.item(r, 0).checkState() != want:
                self.tbl.item(r, 0).setCheckState(want)
            state = "Parada" if not running else ("No ar" if d.connected else d.status)
            color = self.theme["good"] if running and d.connected else (self.theme["warn"] if running else self.theme["muted"])
            texts = (c["name"], state)
            for col, txt in enumerate(texts):
                it = self.tbl.item(r, col)
                if it.text() != txt:
                    it.setText(txt)
            st = self.tbl.item(r, 1)
            if st.data(Qt.UserRole) != color:
                st.setData(Qt.UserRole, color)
                st.setForeground(QColor(color))
            record_button = getattr(self, "_station_record_buttons", {}).get(c["id"])
            if record_button is not None:
                recording = bool(d and d.recording_path)
                record_button.setText("■ Parar gravação" if recording else "● Gravar")
                record_button.setEnabled(bool(d and d.running) or recording)
                record_button.setToolTip(("Gravando WAV: " + str(d.recording_path)) if recording else "Gravar o áudio processado desta estação em WAV")
            record_info = getattr(self, "_station_record_info", {}).get(c["id"])
            if record_info is not None:
                recording = bool(d and d.recording_path)
                record_info.setVisible(recording)
                if recording:
                    record_info.setStyleSheet("QLabel#stationRecordInfo{color:#dc4545;font-size:11px;font-weight:600;border:0;padding:2px 4px;}")
                    started = getattr(d, "recording_started_at", None)
                    elapsed = max(0, int(time.monotonic() - started)) if started else 0
                    hh, rem = divmod(elapsed, 3600)
                    mm, ss = divmod(rem, 60)
                    destination = str(d.recording_path)
                    record_info.setText(f"● GRAVANDO  {hh:02d}:{mm:02d}:{ss:02d}  ·  Destino: {destination}")
                    record_info.setToolTip(destination)
                elif d and getattr(d, "recording_error", None):
                    record_info.setText("Falha na gravação: " + str(d.recording_error))
                    record_info.setVisible(True)
                    record_info.setStyleSheet("QLabel#stationRecordInfo{color:#d97706;font-size:11px;font-weight:600;border:0;padding:2px 4px;}")
            detail_refs = getattr(self, "_station_record_detail", {}).get(c["id"])
            open_folder_button = getattr(self, "_station_record_open", {}).get(c["id"])
            if detail_refs:
                detail_row, detail_label = detail_refs
                detail_row.setVisible(recording)
                if recording:
                    path = str(d.recording_path)
                    cache = self._station_record_stats_cache.get(c["id"], {})
                    now_mono = time.monotonic()
                    if cache.get("path") != path or now_mono - cache.get("checked_at", 0) >= 2.0:
                        try:
                            file_bytes = os.path.getsize(path) if os.path.isfile(path) else 0
                            free_bytes = shutil.disk_usage(os.path.dirname(os.path.abspath(path)) or os.getcwd()).free
                            cache = {"path": path, "checked_at": now_mono, "file_bytes": file_bytes, "free_bytes": free_bytes}
                        except OSError as exc:
                            cache = {"path": path, "checked_at": now_mono, "error": str(exc)}
                        self._station_record_stats_cache[c["id"]] = cache
                    if "error" in cache:
                        detail_label.setText("Não foi possível consultar o arquivo ou o espaço livre: " + cache["error"])
                        detail_label.setStyleSheet("color:#d97706;font-weight:600;")
                    else:
                        size_mb = cache.get("file_bytes", 0) / (1024 * 1024)
                        free_bytes = cache.get("free_bytes", 0)
                        free_gb = free_bytes / (1024 ** 3)
                        # Proteção por estação: avisa com 1 GB e encerra apenas o WAV
                        # ao atingir 256 MB, preservando a transmissão ao vivo.
                        warning_limit = 1024 ** 3
                        critical_limit = 256 * 1024 ** 2
                        if free_bytes <= critical_limit and d and d.recording_path:
                            stopped_path = d.stop_recording()
                            d.recording_error = ("Gravação interrompida com segurança: espaço livre no disco "
                                                 "atingiu 256 MB. A transmissão permaneceu no ar.")
                            d.event("erro", d.recording_error)
                            self._log_line(f"[{c.get('name', 'Estação')}] {d.recording_error} Arquivo: {stopped_path}")
                            detail_label.setStyleSheet("color:#dc4545;font-weight:700;")
                            detail_label.setText(d.recording_error)
                        elif free_bytes <= warning_limit:
                            detail_label.setStyleSheet("color:#d97706;font-weight:700;")
                            detail_label.setText(f"ATENÇÃO: pouco espaço em disco · WAV: {size_mb:.2f} MB · Livre: {free_gb:.2f} GB. A gravação será encerrada ao atingir 256 MB livres.")
                        else:
                            detail_label.setStyleSheet("")
                            detail_label.setText(f"Arquivo WAV: {size_mb:.2f} MB  ·  Espaço livre no disco: {free_gb:.2f} GB")
                    detail_label.setToolTip(path)
                else:
                    detail_label.setText("")
            if open_folder_button is not None:
                open_folder_button.setEnabled(recording)
                open_folder_button.setVisible(recording)
            refs = getattr(self, "_station_card_refs", {}).get(c["id"])
            if refs:
                state_label, toggle, source_summary, processing_label, summary_label = refs
                state_label.setText("● NO AR" if running and d.connected else ("● CONECTANDO" if running else "● PARADA"))
                state_label.setStyleSheet(f"color:{color};font-weight:800")
                mode = c.get("audio_source_mode", "input")
                if mode == "output":
                    source_desc = "Alto-falante: " + (c.get("audio_output_device") or "não selecionado")
                else:
                    source_desc = "Entrada: " + (c.get("audio_input_device") or "não selecionada")
                source_summary.setText(self._station_source_text(c))
                source_summary.setToolTip(source_desc)
                summary_label.setText(self._fmt_text(c))
                summary_label.setToolTip(self._fmt_text(c) + " · " + self._srv_text(c))
                try:
                    # O indicador representa a cadeia VST2/VST3 da estação.
                    active_processing = bool(d and d.processing_active())
                except Exception:
                    active_processing = False
                bypass_button = getattr(self, "_station_visual_refs", {}).get(c["id"], {}).get("bypass")
                bypass_on = bool(c.get("processing_bypass", False))
                if bypass_button is not None:
                    bypass_button.blockSignals(True)
                    bypass_button.setChecked(bypass_on)
                    bypass_button.setText("BYPASS ATIVO" if bypass_on else "BYPASS")
                    bypass_button.setToolTip("Processamento VST desviado nesta estação. Clique para reativar o MGA Processador." if bypass_on else "Desvia o MGA Processador VST2 desta estação. Ganho de saída e limiter final de segurança permanecem.")
                    bypass_button.blockSignals(False)
                processing_label.setText("■ BYPASS GERAL ATIVO" if bypass_on else ("● Processamento ativo" if active_processing else "○ Processamento inativo"))
                processing_label.setStyleSheet(
                    "font-size:11px;font-weight:700;padding:5px 8px;border-radius:6px;border:0;"
                    + ("color:#d97706;background:rgba(217,119,6,0.14);" if bypass_on else ("color:#20a464;background:rgba(32,164,100,0.12);" if active_processing else "color:palette(mid);background:palette(alternate-base);"))
                )
                toggle.setText("■ Parar" if running else "▶ Iniciar")
                toggle.setObjectName("stationStop" if running else "stationStart")
                toggle.style().unpolish(toggle); toggle.style().polish(toggle)
                visual = getattr(self, "_station_visual_refs", {}).get(c["id"])
                if visual:
                    fader = visual.get("fader")
                    if fader is not None and not fader.isSliderDown():
                        desired = int(float(c.get("output_gain_db", 0.0) or 0.0) * 10)
                        if fader.value() != desired:
                            fader.blockSignals(True); fader.setValue(desired); fader.blockSignals(False)
                            visual["fader_value"].setText(f"{desired / 10.0:+.1f} dB")
                    elapsed = int(d.connected_seconds()) if d else 0
                    listeners = d.listeners if d and d.running and d.listeners is not None else "—"
                    peak_listeners = max(int(c.get("peak",0) or 0), int(d.server_peak or 0) if d else 0)
                    sent = (d.bytes_sent / 1048576.0) if d else 0.0
                    errors = int(getattr(d,"attempts",0) or 0) if d else 0
                    reconnects = int(getattr(d,"reconnects",0) or 0) if d else 0
                    visual["metrics"].setText(f"{elapsed//3600:02d}h {elapsed%3600//60:02d}m {elapsed%60:02d}s  ·  Enviados: {sent:.2f} MB  ·  Erros/tentativas: {errors}  ·  Reconexões: {reconnects}  ·  Ouvintes: {listeners} ({peak_listeners} pico)")
                    now_title = self.engine.station_now_playing.get(c["id"]) or self.engine.now_playing or c.get("station_title") or "Sem metadados"
                    visual["program"].setText(f"Programa  ·  {now_title}  ·  Fonte: {self._station_source_text(c)}")
                    gr = float(getattr(d, "last_gain_reduction_db", 0.0) or 0.0) if d else 0.0
                    visual["processing"].setText(("● Processamento ativo" if active_processing else "○ Processamento inativo") + (f" · redução {gr:.1f} dB" if active_processing else ""))
        if hasattr(self, "lb_dsp_activity"):
            if self.chk_dsp_bypass.isChecked():
                self.lb_dsp_activity.setText("Processamento desviado — limitador de segurança mantido")
            else:
                reductions = [float(getattr(item, "last_gain_reduction_db", 0.0) or 0.0) for item in self.engine.dests.values()]
                gr = max(reductions, default=float(getattr(self.engine.proc, "last_gain_reduction_db", 0.0) or 0.0))
                self.lb_dsp_activity.setText(f"Processamento ligado · maior redução nas estações: {gr:.1f} dB")
        self._tbl_loading = False

    def _start_station_previews(self):
        """Inicia a modulação de cada fonte salva, sem colocar a transmissão no ar."""
        for cfg in list(self._dests()):
            try:
                result = self.engine.preview_dest_source(cfg)
                if result.startswith("Falha") or result.startswith("Fonte não alterada"):
                    self._log_line(f"[{cfg.get('name', 'Estação')}] Pré-escuta indisponível: {result}")
            except Exception as exc:
                self._log_line(f"[{cfg.get('name', 'Estação')}] Pré-escuta indisponível: {exc}")

    def _migrate_station_sources(self):
        """Converte fontes compartilhadas antigas para uma seleção própria por estação."""
        changed = False
        for cfg in self.cfg.get("destinations", []):
            if cfg.get("audio_source_mode", "shared") == "shared":
                previous_kind = self.cfg.get("input_source", "input")
                if previous_kind == "output":
                    cfg["audio_source_mode"] = "output"
                    cfg["audio_output_device"] = cfg.get("audio_output_device") or self.cfg.get("output_device", "")
                else:
                    cfg["audio_source_mode"] = "input"
                    cfg["audio_input_device"] = cfg.get("audio_input_device") or self.cfg.get("input_device", "")
                changed = True
            elif not cfg.get("audio_source_mode"):
                cfg["audio_source_mode"] = "input"
                changed = True
        if changed:
            self.s.save()

    def _station_gain_changed(self, station_id, gain_db, persist=False):
        cfg = next((item for item in self._dests() if item.get("id") == station_id), None)
        if cfg is None:
            return
        cfg["output_gain_db"] = float(gain_db)
        d = self.engine.dests.get(station_id)
        if d and getattr(d, "station_processor", None):
            d.station_processor.set_output_gain_db(float(gain_db))
        self._schedule_recovery_save()
        if persist:
            self.s.save()

    def _preview_station_source(self, cfg, restore=False):
        station_id = cfg.get("id")
        if restore:
            exists = any(item.get("id") == station_id for item in self._dests())
            if exists:
                result = self.engine.apply_dest(cfg)
                if result.startswith("Falha") or result.startswith("Fonte não alterada"):
                    raise RuntimeError(result)
                return "Fonte anterior restaurada."
            self.engine.remove_dest(station_id)
            return "Pré-escuta cancelada."
        result = self.engine.preview_dest_source(cfg)
        if result.startswith("Falha") or result.startswith("Fonte não alterada"):
            raise RuntimeError(result)
        return result

    def _add_dest(self):
        dlg = DestDialog(new_destination(self._dests()), parent=self, engine=self.engine,
                         on_gain_changed=self._station_gain_changed, on_source_preview=self._preview_station_source)
        if dlg.exec():
            cfg = dlg.result_cfg()
            self._dests().append(cfg)
            result = self.engine.apply_dest(cfg)
            if result.startswith("Falha") or result.startswith("Fonte não alterada"):
                self._dests().pop()
                self.engine.remove_dest(cfg.get("id"))
                QMessageBox.warning(self, "Fonte de áudio", result)
                return
            if not self.s.save():
                self._dests().pop()
                self.engine.remove_dest(cfg.get("id"))
                QMessageBox.critical(self, "Falha ao salvar estação", self._settings_save_error())
                return
            self._refresh_table()

    def _settings_save_error(self):
        error = getattr(self.s, "last_error", None)
        return f"As configurações não foram gravadas no disco.\n\nDetalhes: {error}" if error else "As configurações não foram gravadas no disco. Verifique a permissão da pasta de dados do MGA Encoder."

    def _edit_dest(self, row=None, tab_index=None, station_id=None):
        if station_id is not None:
            r = next((i for i, item in enumerate(self._dests()) if item.get("id") == station_id), -1)
        else:
            r = self._sel_row() if row is None else row
        if r < 0 or r >= len(self._dests()):
            QMessageBox.information(self, "Configurar estação", "Selecione uma estação válida no painel.")
            return
        original = copy.deepcopy(self._dests()[r])
        target_id = original.get("id")
        d = self.engine.dests.get(target_id)
        running = bool(d and d.running)
        # Mostra uma tela de carregamento antes de construir os seis painéis
        # da estação. Assim, qualquer custo de montagem não aparece como janela
        # branca sem resposta.
        loading = QDialog(self)
        loading.setWindowTitle("MGA Encoder 4.0")
        loading.setWindowModality(Qt.ApplicationModal)
        loading.setFixedSize(360, 104)
        loading_layout = QVBoxLayout(loading)
        loading_label = QLabel("Preparando as configurações da estação…")
        loading_label.setAlignment(Qt.AlignCenter)
        loading_layout.addWidget(loading_label)
        loading.show()
        QApplication.processEvents()
        try:
            dlg = DestDialog(original, running=running, parent=self, engine=self.engine,
                             on_gain_changed=self._station_gain_changed, on_source_preview=self._preview_station_source)
        finally:
            loading.close()
        if tab_index is not None:
            tabs = dlg.findChild(QTabWidget)
            if tabs is not None:
                tabs.setCurrentIndex(tab_index)
        if dlg.exec():
            new = dlg.result_cfg()
            # A cadeia VST já pertence à estação ativa. Não a encerre ao fechar
            # este diálogo: as janelas dos plugins são independentes da tela.
            new["id"] = target_id  # a edição nunca cria uma identidade nova
            new["peak"] = original.get("peak", 0)
            current_row = next((i for i, item in enumerate(self._dests()) if item.get("id") == target_id), -1)
            if current_row < 0:
                QMessageBox.warning(self, "Configurar estação", "Esta estação não está mais cadastrada. Atualize o painel e tente novamente.")
                return

            # Primeiro aplica a alteração no motor; uma troca de fonte recusada
            # não deve ficar gravada como se tivesse sido concluída.
            msg = self.engine.apply_dest(new)
            if msg.startswith("Fonte não alterada") or msg.startswith("Falha ao trocar fonte") or msg.startswith("Falha ao iniciar"):
                self._dests()[current_row] = original
                QMessageBox.warning(self, "Configuração não aplicada", msg)
                self._refresh_table()
                return

            self._dests()[current_row] = new
            if not self.s.save():
                self._dests()[current_row] = original
                self.engine.apply_dest(original)
                QMessageBox.critical(self, "Falha ao salvar estação", self._settings_save_error())
                self._refresh_table()
                return

            self._log_line(f"[{new['name']}] {msg}")
            self.statusBar().showMessage(msg, 10000)
            self._refresh_table()

    def _dup_dest(self):
        r = self._sel_row()
        if r < 0:
            return
        c = copy.deepcopy(self._dests()[r])
        c.update(id=new_destination()["id"], name=c["name"] + " (cópia)", peak=0)
        self._dests().insert(r + 1, c)
        self.s.save()
        self._refresh_table()

    def _remove_dest(self):
        r = self._sel_row()
        if r < 0:
            return
        c = self._dests()[r]
        if QMessageBox.question(self, "Remover", f"Remover a transmissão “{c['name']}”?") != QMessageBox.Yes:
            return
        station_id = c["id"]
        self.engine.remove_dest(station_id)
        del self._dests()[r]
        resume_ids = set(self.cfg.get("resume_destination_ids", []) or [])
        resume_ids.discard(station_id)
        self.cfg["resume_destination_ids"] = sorted(resume_ids)
        self.cfg["resume_on_launch"] = bool(resume_ids)
        self.s.save()
        self._refresh_table()

    def _dest_checked(self, item):
        if self._tbl_loading or item.column() != 0:
            return
        r = item.row()
        if not 0 <= r < len(self._dests()):
            return
        c = self._dests()[r]
        d = self.engine.dests.get(c["id"])
        running = bool(d and d.running)
        want = item.checkState() == Qt.Checked
        if want and not running:
            if not self._start_dest(c):
                self._update_table_cells()
        elif not want and running:
            self.engine.stop_dest(c["id"])
            self._forget_resume_destination(c.get("id"))
        self._update_table_cells()

    def _forget_resume_destination(self, station_id):
        ids = set(self.cfg.get("resume_destination_ids", []) or [])
        ids.discard(station_id)
        self.cfg["resume_destination_ids"] = sorted(ids)
        self.cfg["resume_on_launch"] = bool(ids)
        if not self.s.save():
            self._log_line("[Recuperação] Não foi possível gravar a parada manual: " + self._settings_save_error())

    def _resume_interrupted_destinations(self):
        """Retoma apenas as estações que estavam efetivamente no ar no checkpoint."""
        wanted = set(self.cfg.get("resume_destination_ids", []) or [])
        if not wanted:
            return
        restored = 0
        for cfg in self._dests():
            if cfg.get("id") not in wanted:
                continue
            current = self.engine.dests.get(cfg["id"])
            if current and current.running:
                restored += 1
                continue
            restored += bool(self._start_dest(cfg, auto=True))
        self._log_line(f"[Recuperação] Retomada solicitada para {len(wanted)} estação(ões); {restored} iniciada(s) ou já ativas.")

    def _schedule_vst_recovery_checkpoint(self):
        """Agenda checkpoint após notificação nativa de mudança de parâmetro/preset VST."""
        if not self._quitting and hasattr(self, "_vst_checkpoint_timer"):
            self._vst_checkpoint_timer.start(120)

    def _start_recovery_checkpoint(self):
        if self._quitting:
            return
        if self._recovery_checkpoint_busy:
            self._recovery_checkpoint_pending = True
            return
        self._recovery_checkpoint_busy = True

        def collect():
            global_plugins = self.chain.to_config(refresh=True)
            stations = {}
            for station_id, destination in list(self.engine.dests.items()):
                chain = destination.station_vst
                if chain is not None:
                    stations[station_id] = chain.to_config(refresh=True)
            for station_id, chain in list(self._transient_station_vst_chains.items()):
                if chain is not None:
                    stations[station_id] = chain.to_config(refresh=True)
            return global_plugins, stations

        job = _PluginJob(collect)
        job.signals.finished.connect(self._recovery_checkpoint_finished)
        QThreadPool.globalInstance().start(job)

    def _recovery_checkpoint_finished(self, result, error):
        self._recovery_checkpoint_busy = False
        if error is not None:
            self._log_line("[Checkpoint] Não foi possível consultar o estado dos plugins: " + str(error))
            if getattr(self, "_recovery_checkpoint_pending", False) and not self._quitting:
                self._recovery_checkpoint_pending = False
                self._vst_checkpoint_timer.start(120)
            return
        if self._quitting:
            return
        try:
            global_plugins, station_plugins = result
            self.read_ui()
            self.cfg["vst_plugins"] = global_plugins
            for cfg in self._dests():
                station_id = cfg.get("id")
                if station_id in station_plugins:
                    cfg["station_vst_plugins"] = station_plugins[station_id]
            active_ids = [station_id for station_id, destination in self.engine.dests.items()
                          if destination.running]
            self.cfg["resume_destination_ids"] = active_ids
            self.cfg["resume_on_launch"] = bool(active_ids)
            if self.s.active_profile and self.s.active_profile in self.s.profiles:
                self.s.save_profile(self.s.active_profile)
            if not self.s.save():
                self._log_line("[Checkpoint] Falha ao gravar recuperação: " + self._settings_save_error())
        except Exception as exc:
            self._log_line("[Checkpoint] Erro ao preparar a recuperação: " + str(exc))
        if getattr(self, "_recovery_checkpoint_pending", False) and not self._quitting:
            self._recovery_checkpoint_pending = False
            self._vst_checkpoint_timer.start(120)

    def _start_dest(self, c, auto=False):
        warn = self._auto_fail if auto else self._warn
        err = validate_dest(c)
        if err:
            warn(f"[{c['name']}] {err}")
            return False
        # Fontes exclusivas são abertas pela própria estação em Destination.start().
        # Só a fonte compartilhada depende da captura geral da interface.
        if c.get("audio_source_mode", "shared") == "shared" and not self.engine.capturing:
            self._apply_source()
            if not self.engine.capturing:
                warn("Nenhuma entrada de áudio compartilhada disponível. Verifique a aba “Fonte de áudio” ou escolha uma fonte exclusiva nesta estação.")
                return False
        try:
            self.engine.start_dest(c)
        except FileNotFoundError:
            warn("FFmpeg não encontrado. Reinstale o aplicativo.")
            return False
        except Exception as e:
            warn(f"Não foi possível iniciar “{c['name']}”: {e}")
            return False
        ids = set(self.cfg.get("resume_destination_ids", []) or [])
        ids.add(c.get("id"))
        self.cfg["resume_destination_ids"] = sorted(x for x in ids if x)
        self.cfg["resume_on_launch"] = True
        if not self.s.save():
            self._log_line("[Recuperação] Não foi possível gravar o estado da estação: " + self._settings_save_error())
        return True

    def start_all(self, auto=False):
        started = 0
        self.read_ui()
        for c in self._dests():
            d = self.engine.dests.get(c["id"])
            if c.get("auto_start", True) and not (d and d.running):
                started += bool(self._start_dest(c, auto=auto))
        if not self._dests():
            (self._auto_fail if auto else self._warn)("Adicione uma transmissão primeiro (botão Adicionar).")
        self.s.save()
        self._update_table_cells()

    def stop_all(self):
        self.engine.stop_all(manual=True)
        self.cfg["resume_destination_ids"] = []
        self.cfg["resume_on_launch"] = False
        self.s.save()
        self._update_table_cells()

    def _send_title(self):
        """Metadados são gerenciados individualmente na janela de cada estação."""
        return

    def _auto_fail(self, msg):
        self.log.appendPlainText("Início automático não realizado: " + msg)
        self.tray.showMessage("MGA Encoder", "Início automático falhou: " + msg, QSystemTrayIcon.Warning, 4000)

    def _warn(self, msg):
        QMessageBox.warning(self, "MGA Encoder", msg)

    # ================================================================ loop de atualização
    def _ui_visible(self):
        return self.isVisible() and not self.isMinimized()

    def _apply_timer_interval(self):
        if not hasattr(self, "timer"):
            return
        """Janela visível: medidores rápidos; janela oculta: suspende desenho para poupar CPU."""
        visible = self._ui_visible()
        ms = 1000 if not visible else (300 if self.cfg.get("light_mode") else 150)
        if self.timer.interval() != ms:
            self.timer.setInterval(ms)
        if hasattr(self, "meter_timer"):
            if visible and not self.meter_timer.isActive():
                self.meter_timer.start(33)
            elif not visible and self.meter_timer.isActive():
                self.meter_timer.stop()
        self.engine.process_when_idle = visible

    def _refresh_meters(self):
        """Atualiza somente os VUs com os picos calculados pelos workers de áudio."""
        if not self._ui_visible():
            return
        e = self.engine
        if hasattr(self, "meter"):
            self.meter.set_levels(e.level[0], e.level[1], e.in_level[0], e.in_level[1])
        if hasattr(self, "sp_gain"):
            self.sp_gain.set_level(max(e.in_level))
        if hasattr(self, "sp_output_gain"):
            self.sp_output_gain.set_level(max(e.level))
        for station_id, visual in getattr(self, "_station_visual_refs", {}).items():
            d = e.dests.get(station_id)
            levels = list(getattr(d, "level_dbfs", [-90.0, -90.0])) if d else [-90.0, -90.0]
            left = levels[0] if levels else -90.0
            right = levels[1] if len(levels) > 1 else left
            for key in ("vu_meter", "mini_vu"):
                widget = visual.get(key)
                if widget is not None:
                    widget.set_levels(left, right)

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
        QThreadPool.globalInstance().start(job)

    def _tick(self):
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
            if not e.streaming:
                self._log_line("Sinal de áudio detectado — iniciando as transmissões.")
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
        self._update_table_cells()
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

    # ================================================================ plugins VST2 / VST3
    def _run_bg(self, work, done):
        """Executa 'work' numa thread e chama 'done(resultado)' na interface (a janela não trava)."""
        def run():
            try:
                res = work()
            except Exception as ex:                       # nunca deixa a thread morrer em silêncio
                res = ex
            self._bg_done.put((done, res))
        threading.Thread(target=run, daemon=True).start()

    def _set_vst_busy(self, text):
        self.lb_vst_busy.setText(text)
        for b in self.vst_btns:
            b.setEnabled(not text)

    def _load_plugins(self):
        entries = list(self.cfg.get("vst_plugins", []))
        self.chain.set_master(bool(self.cfg["vst_enabled"]))
        if entries:
            self._plugins_loading = True
            self._set_vst_busy("Carregando plugins…")

            def work():
                for entry in entries:
                    try:
                        self.chain.add(entry["path"], entry.get("enabled", True), entry.get("state"))
                    except Exception as ex:
                        self.chain.add_failed(entry, str(ex))
            def loaded(_):
                self._plugins_loading = False
                self._set_vst_busy("")
                self._vst_refresh()
                self.save()
            self._run_bg(work, loaded)
        else:
            self._plugins_loading = False
        self._vst_refresh()
    def _vst_refresh(self, select=None):
        self._loading = True
        self.vst_list.clear()
        for it in self.chain.items:
            tag = f"[{it['kind']}] " if it.get("kind") else ""
            extra = "   ⚠ " + it["error"] if it["error"] else ("   (janela aberta)" if it.get("editor_open") else "")
            li = QListWidgetItem(f"{tag}{it['name']}{extra}")
            li.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            li.setCheckState(Qt.Checked if it["enabled"] else Qt.Unchecked)
            li.setToolTip(it["path"])
            self.vst_list.addItem(li)
        if select is not None:
            self.vst_list.setCurrentRow(select)
        self._loading = False

    def _vst_toggled(self, item):
        if not self._loading:
            self.chain.set_enabled(self.vst_list.row(item), item.checkState() == Qt.Checked)

    def _vst_add_paths(self, paths):
        if not paths:
            return
        self._set_vst_busy(f"Carregando {len(paths)} plugin(s)… (o programa continua funcionando)")

        def work():
            errs = []
            for p in paths:
                try:
                    self.chain.add(p)
                except Exception as ex:
                    errs.append(f"{p}\n  → {ex}")
            return errs

        def done(errs):
            self._set_vst_busy("")
            self._vst_refresh()
            if isinstance(errs, Exception):
                errs = [str(errs)]
            if errs:
                self._warn("Não foi possível carregar:\n\n" + "\n\n".join(errs))
        self._run_bg(work, done)

    def _show_found(self, found, info, title):
        """Lista os plugins achados para o usuário marcar quais adicionar."""
        extra = []
        if info.get("x86"):
            extra.append(f"{info['x86']} plugin(s) de 32 bits ignorado(s) (o programa é de 64 bits)")
        if info.get("outras"):
            extra.append(f"{info['outras']} DLL(s) que não são plugins ignorada(s)")
        if not found:
            return self._warn("Nenhum plugin de 64 bits foi encontrado.\n\n" + ("\n".join(extra) if extra else
                              "Confira se a pasta tem plugins VST2 (.dll) ou VST3 (.vst3) de 64 bits."))
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(680, 480)
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel(f"{len(found)} plugin(s) encontrado(s). Marque os que quer adicionar:"))
        lw = QListWidget()
        lw.setSelectionMode(QListWidget.ExtendedSelection)
        for p, kind in found:
            li = QListWidgetItem(f"[{kind}] " + p.replace("\\", "/").split("/")[-1])
            li.setData(Qt.UserRole, p)
            li.setToolTip(p)
            lw.addItem(li)
        lay.addWidget(lw)
        if extra:
            n = QLabel(" · ".join(extra))
            n.setObjectName("hint")
            n.setWordWrap(True)
            lay.addWidget(n)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        if dlg.exec():
            self._vst_add_paths([i.data(Qt.UserRole) for i in lw.selectedItems()])

    def _vst_scan(self):
        self._set_vst_busy("Procurando plugins instalados…")
        folders = list(self.cfg.get("plugin_folders", []))

        def done(res):
            self._set_vst_busy("")
            if isinstance(res, Exception):
                return self._warn(f"Falha ao procurar: {res}")
            self._show_found(res[0], res[1], "Plugins encontrados (64 bits)")
        self._run_bg(lambda: vstchain.scan_installed(folders), done)

    def _vst_scan_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Escolha a pasta onde estão os plugins (VST2 .dll ou VST3)")
        if not d:
            return
        folders = self.cfg.setdefault("plugin_folders", [])
        if d not in folders:
            folders.append(d)                                 # lembra a pasta: “Procurar instalados” também a varre
        self._set_vst_busy("Lendo a pasta…")

        def done(res):
            self._set_vst_busy("")
            if isinstance(res, Exception):
                return self._warn(f"Falha ao ler a pasta: {res}")
            self._show_found(res[0], res[1], "Plugins nesta pasta")
        self._run_bg(lambda: vstchain.scan_folder(d), done)

    def _vst_add_file(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Adicionar plugin VST2 (arquivo DLL)", "",
                                                "Plugins VST2 (*.dll);;Todos os arquivos (*.*)")
        self._vst_add_paths(paths)

    def _vst_add_vst3_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Selecione a pasta do plugin VST3 (terminada em .vst3)")
        if not path:
            return
        if not path.lower().endswith(".vst3"):
            return self._warn("Selecione a pasta do plugin VST3, cujo nome termina em .vst3.")
        self._vst_add_paths([path])

    def _vst_edit(self):
        i = self.vst_list.currentRow()
        if i < 0:
            return self._warn("Selecione um plugin da lista e clique em “Abrir janela do plugin”.")
        try:
            self.chain.show_editor(i)             # abre a janela no processo de plugins e volta na hora
        except Exception as ex:
            return self._warn(f"Não foi possível abrir a janela do plugin: {ex}")
        self._vst_refresh(select=i)

    def _vst_move(self, d):
        i = self.vst_list.currentRow()
        if i >= 0:
            self._vst_refresh(select=self.chain.move(i, d))

    def _vst_remove(self):
        i = self.vst_list.currentRow()
        if i >= 0:
            self._set_vst_busy("Removendo…")
            self._run_bg(lambda: self.chain.remove(i), lambda _: (self._set_vst_busy(""), self._vst_refresh()))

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
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def changeEvent(self, ev):
        super().changeEvent(ev)
        if (ev.type() == QEvent.WindowStateChange and self.isMinimized()
                and self.cfg.get("minimize_to_tray", True) and self.tray.isVisible()):
            QTimer.singleShot(120, self._to_tray)     # espera a animação do Windows terminar antes de esconder

    def _to_tray(self):
        if self.isMinimized():
            self.hide()
            self.setWindowState(Qt.WindowNoState)     # ao reabrir volta normal (não "minimizada fantasma")

    def nativeEvent(self, eventType, message):
        # Durante reinicialização/desligamento do Windows, preservar o checkpoint
        # das estações no ar. Fechamento voluntário continua limpando a retomada.
        if sys.platform == "win32":
            try:
                from ctypes import wintypes
                msg = ctypes.cast(int(message), ctypes.POINTER(wintypes.MSG)).contents
                if msg.message == 0x0011:  # WM_QUERYENDSESSION
                    self._system_shutdown = True
                elif msg.message == 0x0016:  # WM_ENDSESSION
                    self._system_shutdown = bool(msg.wParam)
            except Exception:
                pass
        return super().nativeEvent(eventType, message)

    def closeEvent(self, ev):
        if not self._quitting and not self._system_shutdown and self.engine.streaming and self.tray.isVisible():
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
        if hasattr(self, "_recovery_checkpoint_timer"):
            self._recovery_checkpoint_timer.stop()
        if hasattr(self, "_vst_checkpoint_timer"):
            self._vst_checkpoint_timer.stop()
        if self._system_shutdown:
            # Reinicialização/desligamento do Windows não é uma saída voluntária.
            self.cfg["resume_destination_ids"] = [sid for sid, dest in self.engine.dests.items() if dest.running]
            self.cfg["resume_on_launch"] = bool(self.cfg["resume_destination_ids"])
            self.cfg["vst_plugins"] = self.chain.to_config(refresh=False)
            for cfg in self._dests():
                station_id = cfg.get("id")
                dest = self.engine.dests.get(station_id)
                chain = dest.station_vst if dest and dest.station_vst is not None else self._transient_station_vst_chains.get(station_id)
                if chain is not None:
                    # No encerramento do Windows, consultar o host agora para capturar
                    # o último ajuste mesmo que o debounce ainda não tenha terminado.
                    cfg["station_vst_plugins"] = chain.to_config(refresh=True)
        else:
            # Encerramento solicitado é limpo: não retomar no próximo boot.
            self.cfg["resume_destination_ids"] = []
            self.cfg["resume_on_launch"] = False
        try:
            self.save()
        finally:
            self.engine.close()
            self.tray.hide()
