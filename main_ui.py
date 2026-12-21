"""Construção das telas da janela principal (mixin do MainWindow)."""
import os
import shutil
import csv
import time

from PySide6.QtCore import QByteArray, Qt, QUrl
from PySide6.QtGui import (QAction, QColor, QDesktopServices, QGuiApplication, QPixmap)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QDialog, QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QListWidget, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
    QRadioButton, QScrollArea, QSizePolicy, QSystemTrayIcon, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

import alerts
import rds
import themes
from widgets import WheelComboBox as QComboBox, WheelSpinBox as QSpinBox, WheelDoubleSpinBox as QDoubleSpinBox
from version import AUTHOR, __version__
from widgets import Fader, LevelMeter
from ui_common import (QCheckBox, _AUDIO_DEVICE_CACHE, _IO_POOL, _PluginJob, _PluginJobSignals, resource, make_icon, validate_dest, WatermarkPage, SERVER_TYPES, SERVER_SHORT, SAMPLERATES, FORMAT_SHORT, FORMATS, BITRATES, _station_vst_configs_equal)  # noqa: F401
from dest_dialog import DestDialog  # noqa: F401


class UiBuildMixin:
    """Construção das telas da janela principal (mixin do MainWindow)."""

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

        cap_in = QLabel("ENTRADA · PRÉ-DSP")
        cap_in.setObjectName("cap")
        cap_in.setFixedHeight(18)
        cap_in.setWordWrap(False)
        faders_layout.addWidget(cap_in)

        self.sp_gain = Fader(compact=True)
        self.sp_gain.setMinimumWidth(0)
        self.sp_gain.setFixedHeight(78)
        self.sp_gain.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.sp_gain.setToolTip("Ganho de entrada: ajusta o áudio capturado antes do DSP e dos plugins. Duplo clique = 0 dB.")
        self.sp_gain.valueChanged.connect(self._apply_gain)
        faders_layout.addWidget(self.sp_gain)

        cap_out = QLabel("SAÍDA · PÓS-DSP")
        cap_out.setObjectName("cap")
        cap_out.setFixedHeight(18)
        cap_out.setWordWrap(False)
        faders_layout.addWidget(cap_out)

        self.sp_output_gain = Fader(compact=True)
        self.sp_output_gain.setMinimumWidth(0)
        self.sp_output_gain.setFixedHeight(78)
        self.sp_output_gain.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.sp_output_gain.setToolTip("Ganho de saída: ajusta o áudio depois do DSP e dos plugins, imediatamente antes do stream. Duplo clique = 0 dB.")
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
                           ("clipping", "Clipping na entrada"), ("dsp", "Processamento DSP"),
                           ("tempo_dsp", "Tempo de processamento"), ("clip_saida", "Sobrecarga na saída"),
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
        g2 = QGroupBox("PLUGINS DE ÁUDIO — VST2 (.dll) E VST3")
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

        automatic = QGroupBox("Inicialização e transmissões")
        auto_layout = QVBoxLayout(automatic)
        auto_layout.setContentsMargins(14, 18, 14, 12)
        auto_layout.setSpacing(8)

        self.chk_win = QCheckBox("Iniciar o MGA Encoder junto com o Windows")
        self.chk_min = QCheckBox("Ao iniciar com o Windows, abrir minimizado na bandeja do sistema")
        self.chk_auto = QCheckBox("Iniciar automaticamente as estações ao detectar sinal de áudio")

        for cb in (self.chk_win, self.chk_min, self.chk_auto):
            cb.setMinimumHeight(28)
            cb.setCursor(Qt.PointingHandCursor)
            auto_layout.addWidget(cb)

        self.chk_win.toggled.connect(self._apply_startup)
        self.chk_min.toggled.connect(self._apply_startup)
        self.chk_auto.toggled.connect(self._apply_auto)

        auto_note = QLabel(
            "Com a segunda opção desmarcada, o Encoder abre normalmente na tela. "
            "A detecção de áudio usa a sensibilidade padrão e inicia as estações "
            "configuradas para início automático."
        )
        auto_note.setObjectName("hint")
        auto_note.setWordWrap(True)
        auto_layout.addWidget(auto_note)
        root.addWidget(automatic)

        meters = QGroupBox("Medidores e loudness")
        meters_layout = QFormLayout(meters)
        meters_layout.setContentsMargins(14, 18, 14, 12)
        self.cb_meter_mode = QComboBox()
        for label, key in (("Pico", "peak"), ("Pico verdadeiro (TP)", "truepeak"), ("VU (RMS)", "rms")):
            self.cb_meter_mode.addItem(label, key)
        self.cb_meter_mode.setToolTip("Pico: maior amostra. Pico verdadeiro: inclui picos entre amostras (ITU-R BS.1770). "
                                      "VU: nível médio RMS, integração de ~300 ms.")
        self.cb_meter_mode.currentIndexChanged.connect(self._meter_mode_changed)
        self.sp_lufs_target = QDoubleSpinBox()
        self.sp_lufs_target.setRange(-40.0, -5.0)
        self.sp_lufs_target.setSingleStep(0.5)
        self.sp_lufs_target.setDecimals(1)
        self.sp_lufs_target.setSuffix(" LUFS")
        self.sp_lufs_target.setValue(float(self.cfg.get("lufs_target", -16.0)))
        self.sp_lufs_target.valueChanged.connect(self._lufs_target_changed)
        self.cb_lufs_preset = QComboBox()
        for label, value in (("Rádio na internet, música (AES TD1008): -16 LUFS", -16.0),
                             ("Rádio na internet, fala ou mista (AES TD1008): -18 LUFS", -18.0),
                             ("Spotify, YouTube, Tidal, Amazon: -14 LUFS", -14.0),
                             ("Broadcast europeu (EBU R128): -23 LUFS", -23.0),
                             ("Personalizado", None)):
            self.cb_lufs_preset.addItem(label, value)
        self.cb_lufs_preset.activated.connect(
            lambda i: self.cb_lufs_preset.itemData(i) is not None and self.sp_lufs_target.setValue(self.cb_lufs_preset.itemData(i)))
        meters_layout.addRow("Tipo de medidor das estações", self.cb_meter_mode)
        meters_layout.addRow("Referência de loudness", self.cb_lufs_preset)
        meters_layout.addRow("Meta de loudness (alvo)", self.sp_lufs_target)
        meters_note = QLabel("O LUFS de cada estação fica verde a ±1 LU da meta (a tolerância do EBU R128 para programas ao vivo), "
                             "amarelo até ±3 LU e vermelho além disso. A meta também é usada pelo nivelamento automático, "
                             "que se liga em Configurações da estação > Processamento.")
        meters_note.setObjectName("hint")
        meters_note.setWordWrap(True)
        meters_layout.addRow(meters_note)
        root.addWidget(meters)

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
