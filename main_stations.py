"""Lista de transmissões e cartões das estações (mixin do MainWindow)."""
import os
import shutil
import copy
import time

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import (QColor, QDesktopServices)
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QColorDialog, QFrame, QHBoxLayout, QLabel,
    QMessageBox, QPushButton,
    QSlider, QSizePolicy, QSystemTrayIcon, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from widgets import SnapSlider, StationLedMeter, lufs_status
from settings import (new_destination)
from ui_common import (QCheckBox, _AUDIO_DEVICE_CACHE, _IO_POOL, _PluginJob, _PluginJobSignals, resource, make_icon, validate_dest, WatermarkPage, SERVER_TYPES, SERVER_SHORT, SAMPLERATES, FORMAT_SHORT, FORMATS, BITRATES, _station_vst_configs_equal)  # noqa: F401
from dest_dialog import DestDialog  # noqa: F401


class StationsMixin:
    """Lista de transmissões e cartões das estações (mixin do MainWindow)."""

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
            bypass.setToolTip("Desvia os plugins VST2/VST3 desta estação, mantendo o áudio, o ganho de saída e o limitador de segurança.")
            bypass.setStyleSheet("QPushButton:checked{background:#b45309;color:#ffffff;border:1px solid #d97706;font-weight:800;}")
            bypass.clicked.connect(lambda checked=False, sid=station_id: self._station_processing_bypass(sid, checked))

            toggle = QPushButton("▶ Iniciar"); toggle.setObjectName("stationStart")
            toggle.setCursor(Qt.PointingHandCursor)
            toggle.setMinimumHeight(36)
            toggle.setMinimumWidth(70)
            head.addWidget(toggle)
            mini_vu = StationLedMeter(compact=True)
            mini_vu.setObjectName("stationMiniVu")
            mini_vu.setMinimumWidth(132)
            mini_vu.setMaximumWidth(190)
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
            vu_row = QWidget()
            vu_row_layout = QHBoxLayout(vu_row)
            vu_row_layout.setContentsMargins(0, 0, 0, 0)
            vu_row_layout.setSpacing(9)
            vu_row_layout.addWidget(station_vu, 1)

            # Loudness exibido ao lado do VU: short-term em destaque, M e I auxiliares.
            lufs_panel = QFrame()
            lufs_panel.setObjectName("stationLufsPanel")
            lufs_panel.setFixedWidth(126)
            lufs_layout = QVBoxLayout(lufs_panel)
            lufs_layout.setContentsMargins(6, 2, 6, 2)
            lufs_layout.setSpacing(0)
            lufs_caption = QLabel("SHORT-TERM LUFS")
            lufs_caption.setObjectName("stationMeta")
            lufs_caption.setAlignment(Qt.AlignCenter)
            lufs_caption.setStyleSheet("font-size:8px;font-weight:800;letter-spacing:.35px;")
            lufs_value = QLabel("—.-")
            lufs_value.setObjectName("stationDb")
            lufs_value.setAlignment(Qt.AlignCenter)
            lufs_value.setStyleSheet("font-size:20px;font-weight:800;color:#54b6ff;")
            lufs_detail = QLabel("M —.-  ·  I —.-")
            lufs_detail.setObjectName("stationMeta")
            lufs_detail.setAlignment(Qt.AlignCenter)
            lufs_detail.setStyleSheet("font-size:8px;")
            lufs_value.setToolTip("Loudness Short-term (3 segundos), medido no áudio final enviado ao encoder conforme ITU-R BS.1770.")
            lufs_detail.setToolTip("M = Momentary (400 ms) · I = Integrated com gating absoluto e relativo.")
            lufs_layout.addWidget(lufs_caption)
            lufs_layout.addWidget(lufs_value, 1)
            lufs_layout.addWidget(lufs_detail)
            vu_row_layout.addWidget(lufs_panel, 0)
            detail_layout.addWidget(vu_row)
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
            station_fader = SnapSlider(Qt.Horizontal)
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
            self._station_visual_refs[station_id] = {"card":card,"color_button":color_btn,"vu_meter":station_vu,"mini_vu":mini_vu,"lufs_value":lufs_value,"lufs_detail":lufs_detail,"metrics":metrics,"program":program,"processing":processing_detail,"bypass":bypass,"fader":station_fader,"fader_value":fader_value}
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
                    # O indicador representa a cadeia completa da estação:
                    # DSP interno + VST2/VST3 habilitados e carregados.
                    active_processing = bool(d and d.processing_active())
                except Exception:
                    active_processing = False
                bypass_button = getattr(self, "_station_visual_refs", {}).get(c["id"], {}).get("bypass")
                bypass_on = bool(c.get("processing_bypass", False))
                if bypass_button is not None:
                    bypass_button.blockSignals(True)
                    bypass_button.setChecked(bypass_on)
                    bypass_button.setText("BYPASS ATIVO" if bypass_on else "BYPASS")
                    bypass_button.setToolTip("Plugins VST desta estação desviados. Clique para reativá-los." if bypass_on else "Desvia os plugins VST2/VST3 desta estação. Ganho de saída e limiter de segurança permanecem.")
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
                    lufs_value_widget = visual.get("lufs_value")
                    lufs_detail_widget = visual.get("lufs_detail")
                    if lufs_value_widget is not None and lufs_detail_widget is not None:
                        short_lufs = getattr(d, "lufs_short_term", None) if d else None
                        momentary_lufs = getattr(d, "lufs_momentary", None) if d else None
                        integrated_lufs = getattr(d, "lufs_integrated", None) if d else None
                        fmt_lufs = lambda value: f"{float(value):.1f}" if value is not None else "—.-"
                        lufs_value_widget.setText(fmt_lufs(short_lufs))
                        color, hint = lufs_status(short_lufs, float(self.cfg.get("lufs_target", -16.0)))
                        if lufs_value_widget.property("lufs_color") != color:
                            lufs_value_widget.setProperty("lufs_color", color)
                            lufs_value_widget.setStyleSheet(f"font-size:20px;font-weight:800;color:{color};")
                        lufs_value_widget.setToolTip(hint + " Short-term (3 s), ITU-R BS.1770.")
                        lufs_detail_widget.setText(f"M {fmt_lufs(momentary_lufs)}  ·  I {fmt_lufs(integrated_lufs)}")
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
                    visual["processing"].setText(("● Processamento ativo" if active_processing else "○ Processamento inativo") + (f" · redução {gr:.1f} dB" if active_processing else "") + (f" · nivelamento {d.auto_level_db:+.1f} dB" if d is not None and c.get("auto_loudness") else ""))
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

    def _start_recovery_checkpoint(self):
        if self._recovery_checkpoint_busy or self._quitting:
            return
        self._recovery_checkpoint_busy = True

        def collect():
            global_plugins = self.chain.to_config(refresh=True)
            stations = {}
            for station_id, destination in list(self.engine.dests.items()):
                chain = destination.station_vst
                if chain is not None:
                    stations[station_id] = chain.to_config(refresh=True)
            return global_plugins, stations

        job = _PluginJob(collect)
        job.signals.finished.connect(self._recovery_checkpoint_finished)
        _IO_POOL.start(job)

    def _recovery_checkpoint_finished(self, result, error):
        self._recovery_checkpoint_busy = False
        if error is not None:
            self._log_line("[Checkpoint] Não foi possível consultar o estado dos plugins: " + str(error))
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
