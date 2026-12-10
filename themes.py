"""Paletas semânticas do MGA Encoder 4.0.

Cada tema define papéis de cor (fundo, superfície, texto, ação e estados).
Os widgets Qt recebem a paleta e uma folha global, evitando cores fixas em
abas, diálogos, menus, campos e cartões.
"""
from PySide6.QtGui import QColor, QPalette

DEFAULT_THEME = "Escuro (padrão)"

THEMES = {
    "Escuro (padrão)": dict(window="#111522", base="#0b1020", text="#f2f4ff", button="#252b45", highlight="#477dff", hl_text="#ffffff", card="#171f38", hint="#b7c2e2", border="#35466f", meter_bg="#080d1b", big="#ffffff", good="#19d3a2", warn="#ffc857", bad="#ff3d62", muted="#8997bb"),
    "Grafite": dict(window="#20242b", base="#171b21", text="#edf0f4", button="#343b46", highlight="#82aef5", hl_text="#101a2a", card="#292f38", hint="#b2bbc8", border="#48515e", meter_bg="#12161c", big="#ffffff", good="#52c98a", warn="#f2c15c", bad="#ef7777", muted="#9ca7b5"),
    "Azul-noite": dict(window="#10172b", base="#080f20", text="#eaf0ff", button="#202b49", highlight="#4388ff", hl_text="#ffffff", card="#17213b", hint="#a9b9dc", border="#344c78", meter_bg="#070d19", big="#ffffff", good="#20d6a0", warn="#ffc857", bad="#ff4268", muted="#8fa1c7"),
    "Oceano": dict(window="#0d2632", base="#071b25", text="#e1f4f8", button="#194354", highlight="#45c3d5", hl_text="#06232b", card="#143543", hint="#a4cbd3", border="#2d6474", meter_bg="#071923", big="#f5ffff", good="#55d6b0", warn="#f5c56a", bad="#ff7d88", muted="#91b8c2"),
    "Esmeralda": dict(window="#12251f", base="#0b1915", text="#e5f5ed", button="#214437", highlight="#55c99b", hl_text="#08251a", card="#19372d", hint="#a9cbbb", border="#386452", meter_bg="#091711", big="#f5fff9", good="#6bd69a", warn="#f3c66b", bad="#f27d7d", muted="#91b4a4"),
    "Violeta": dict(window="#211a32", base="#171126", text="#f0eaff", button="#382b55", highlight="#b19aff", hl_text="#20143a", card="#2b2142", hint="#c0b2df", border="#514174", meter_bg="#120d20", big="#ffffff", good="#68d7ae", warn="#f4c86b", bad="#ff8297", muted="#a99bc9"),
    "Pôr do sol": dict(window="#2b201d", base="#1d1513", text="#fff0e6", button="#493027", highlight="#f39a62", hl_text="#2a1308", card="#392821", hint="#d8b8a8", border="#68483b", meter_bg="#1a110e", big="#fffaf5", good="#a5d879", warn="#f5c56a", bad="#ff8585", muted="#c3a091"),
    "Magenta": dict(window="#281725", base="#1b101b", text="#faeefa", button="#482c45", highlight="#e78ac8", hl_text="#2a1024", card="#352238", hint="#d2afd0", border="#69456a", meter_bg="#160d17", big="#fffaff", good="#65d5b4", warn="#f3ca69", bad="#ff8296", muted="#b99ab8"),
    "Dourado": dict(window="#252116", base="#19160e", text="#f6efd9", button="#453b22", highlight="#e3bd61", hl_text="#261b05", card="#332b1b", hint="#cfc09a", border="#655735", meter_bg="#171309", big="#fffbed", good="#a8d77d", warn="#f1c15b", bad="#f08079", muted="#b8a77c"),
    "Vinho": dict(window="#2b1721", base="#1c0e16", text="#faeaf0", button="#4a2938", highlight="#e8799c", hl_text="#2b101b", card="#38202c", hint="#d7adbd", border="#694255", meter_bg="#170b11", big="#fff8fb", good="#72d59d", warn="#f1c76b", bad="#ff8290", muted="#c19aaa"),
    "Claro": dict(window="#edf1f6", base="#ffffff", text="#202b3a", button="#dce4ef", highlight="#2869bd", hl_text="#ffffff", card="#ffffff", hint="#52647b", border="#c5d0df", meter_bg="#dce4ed", big="#142033", good="#16834c", warn="#a85e08", bad="#b8323c", muted="#63748a"),
    "Menta (claro)": dict(window="#edf6f1", base="#ffffff", text="#19382e", button="#d8eae0", highlight="#167d60", hl_text="#ffffff", card="#ffffff", hint="#526f63", border="#bfd8ca", meter_bg="#d7e8de", big="#102b21", good="#167c45", warn="#9a5c0a", bad="#b8323c", muted="#60796d"),
    "Lavanda (claro)": dict(window="#f3f0fa", base="#ffffff", text="#2a2140", button="#e4def1", highlight="#7052bd", hl_text="#ffffff", card="#ffffff", hint="#655b80", border="#d1c8e5", meter_bg="#e5def0", big="#211833", good="#167c50", warn="#98600d", bad="#b8324c", muted="#756a8e"),
    "Areia (claro)": dict(window="#f6f0e5", base="#fffdf8", text="#382c1e", button="#eadfc9", highlight="#a95b1c", hl_text="#ffffff", card="#fffdf8", hint="#75664f", border="#d8c9ad", meter_bg="#e9dfcc", big="#2a1e12", good="#397a36", warn="#94540b", bad="#ad3030", muted="#7f7059"),
    "Céu (claro)": dict(window="#edf4fb", base="#ffffff", text="#172d45", button="#dce8f5", highlight="#246bb5", hl_text="#ffffff", card="#ffffff", hint="#526d89", border="#c4d5e7", meter_bg="#dce7f2", big="#10243a", good="#187b49", warn="#995c0b", bad="#b8323c", muted="#637d98"),
    "Alto contraste": dict(window="#000000", base="#000000", text="#ffffff", button="#202020", highlight="#ffe04a", hl_text="#000000", card="#101010", hint="#e0e0e0", border="#ffffff", meter_bg="#242424", big="#ffffff", good="#00e676", warn="#ffe04a", bad="#ff5252", muted="#d0d0d0"),
}


def get(name):
    return THEMES.get(name, THEMES[DEFAULT_THEME])


def apply_theme(app, name):
    """Aplica um tema global e consistente a todos os widgets Qt existentes e novos."""
    t = get(name)
    c = {k: QColor(v) for k, v in t.items()}
    p = QPalette()
    roles = {
        QPalette.Window: "window", QPalette.WindowText: "text", QPalette.Base: "base",
        QPalette.AlternateBase: "card", QPalette.Text: "text", QPalette.Button: "button",
        QPalette.ButtonText: "text", QPalette.Highlight: "highlight",
        QPalette.HighlightedText: "hl_text", QPalette.ToolTipBase: "button",
        QPalette.ToolTipText: "text", QPalette.PlaceholderText: "hint", QPalette.Link: "highlight",
    }
    for role, key in roles.items():
        p.setColor(role, c[key])
    for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
        p.setColor(QPalette.Disabled, role, c["muted"])
    app.setPalette(p)
    app.setStyleSheet(f"""
        QWidget {{ color:{t['text']}; }}
        QMainWindow, QDialog {{ background:{t['window']}; }}
        QWidget#stationCardsHost, QScrollArea {{ background:transparent; }}
        QLabel#appBrand {{ color:{t['big']}; font-size:25px; font-weight:700; padding:6px 0; }}
        QLabel#cap, QLabel#hint, QLabel#stationMeta {{ color:{t['hint']}; }}
        QFrame#card, QGroupBox {{ background:{t['card']}; border:1px solid {t['border']}; border-radius:8px; }}
        QGroupBox {{ margin-top:12px; padding-top:9px; }}
        QGroupBox::title {{ subcontrol-origin:margin; left:10px; padding:0 5px; color:{t['text']}; }}
        QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox, QListWidget, QTableWidget {{
            background:{t['base']}; color:{t['text']}; border:1px solid {t['border']}; border-radius:5px; padding:5px;
            selection-background-color:{t['highlight']}; selection-color:{t['hl_text']};
        }}
        QComboBox QAbstractItemView {{ background:{t['base']}; color:{t['text']}; selection-background-color:{t['highlight']}; selection-color:{t['hl_text']}; border:1px solid {t['border']}; }}
        QHeaderView::section {{ background:{t['button']}; color:{t['text']}; border:0; padding:6px; }}
        QPushButton {{ background:{t['button']}; color:{t['text']}; border:1px solid {t['border']}; border-radius:6px; padding:6px 10px; }}
        QPushButton:hover {{ background:{t['highlight']}; color:{t['hl_text']}; border-color:{t['highlight']}; }}
        QPushButton:pressed {{ background:{t['card']}; padding-top:8px; padding-bottom:4px; }}
        QPushButton#stationStart:hover {{ background:{t['good']}; border:1px solid rgba(255,255,255,170); }}
        QPushButton#stationStop:hover {{ background:{t['bad']}; border:1px solid rgba(255,255,255,170); }}
        QPushButton:disabled {{ color:{t['muted']}; background:{t['card']}; }}
        QPushButton#mainNavButton {{ border-radius:9px; padding:8px 13px; min-height:28px; font-weight:650; }}
        QPushButton#addStationButton {{ border-radius:9px; padding:8px 16px; min-height:32px; font-weight:650; }}
        QTabWidget::pane {{ background:{t['card']}; border:1px solid {t['border']}; border-radius:6px; }}
        QTabBar::tab {{ background:{t['button']}; color:{t['text']}; border:1px solid {t['border']}; padding:7px 10px; margin-right:2px; }}
        QTabBar::tab:selected {{ background:{t['highlight']}; color:{t['hl_text']}; border-color:{t['highlight']}; font-weight:700; }}
        QTabBar::tab:hover:!selected {{ background:{t['card']}; }}
        QCheckBox::indicator, QRadioButton::indicator {{ width:14px; height:14px; border:1px solid {t['hint']}; border-radius:3px; background:{t['base']}; }}
        QCheckBox::indicator:checked, QRadioButton::indicator:checked {{ background:{t['highlight']}; border:1px solid {t['highlight']}; }}
        QSlider::groove:horizontal {{ height:6px; background:{t['meter_bg']}; border:1px solid {t['border']}; border-radius:3px; }}
        QSlider::sub-page:horizontal {{ background:{t['highlight']}; border-radius:3px; }}
        QSlider::handle:horizontal {{ background:{t['big']}; border:2px solid {t['highlight']}; width:16px; margin:-7px 0; border-radius:4px; }}
        QProgressBar {{ background:{t['meter_bg']}; color:{t['text']}; border:1px solid {t['border']}; border-radius:4px; text-align:center; }}
        QMenu {{ background:{t['card']}; color:{t['text']}; border:1px solid {t['border']}; }}
        QMenu::item:selected {{ background:{t['highlight']}; color:{t['hl_text']}; }}
        QToolTip {{ background:{t['button']}; color:{t['text']}; border:1px solid {t['border']}; }}
        QScrollBar:vertical {{ background:{t['base']}; width:12px; margin:0; }}
        QScrollBar::handle:vertical {{ background:{t['button']}; min-height:24px; border-radius:5px; }}
        QScrollBar::handle:vertical:hover {{ background:{t['highlight']}; }}
        QSplitter::handle {{ background:{t['border']}; }}
        QLabel {{ selection-background-color:{t['highlight']}; selection-color:{t['hl_text']}; }}
    """)
    return t
