"""Paletas semânticas e identidade visual do MGA Encoder 4.0."""
from PySide6.QtGui import QColor, QPalette

DEFAULT_THEME = "MGA Studio"

THEMES = {
    "MGA Studio": dict(window="#0B1020", base="#0A1226", text="#F1F5FF", button="#202C4B", highlight="#168BFF", hl_text="#FFFFFF", card="#172344", hint="#A9BCE0", border="#304A7B", meter_bg="#060D1C", big="#FFFFFF", good="#16D99A", warn="#FFC857", bad="#FF3D63", muted="#7F91B5", violet="#7657E8", cyan="#39C8FF"),
    "Escuro (padrão)": dict(window="#171b22", base="#10141b", text="#e8edf5", button="#2b3442", highlight="#4b91e2", hl_text="#07182b", card="#202936", hint="#aebbd0", border="#39475a", meter_bg="#0b1017", big="#ffffff", good="#28b86b", warn="#f2b84b", bad="#e35d65", muted="#8794a8"),
    "Grafite": dict(window="#20242b", base="#171b21", text="#edf0f4", button="#343b46", highlight="#82aef5", hl_text="#101a2a", card="#292f38", hint="#b2bbc8", border="#48515e", meter_bg="#12161c", big="#ffffff", good="#52c98a", warn="#f2c15c", bad="#ef7777", muted="#9ca7b5"),
    "Azul-noite": dict(window="#101b2d", base="#0a1423", text="#e4edff", button="#203451", highlight="#55b9ee", hl_text="#071827", card="#172943", hint="#a6bbda", border="#345071", meter_bg="#081321", big="#f5f8ff", good="#4bd49a", warn="#f4c45e", bad="#ff777d", muted="#8fa8ca"),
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
    # Temas legados preservam suas cores; papéis novos recebem equivalentes
    # derivados do destaque para manter compatibilidade visual.
    theme = dict(THEMES.get(name, THEMES[DEFAULT_THEME]))
    theme.setdefault("violet", theme["highlight"])
    theme.setdefault("cyan", theme["highlight"])
    return theme


def apply_theme(app, name):
    """Aplica paleta semântica em todos os widgets Qt, inclusive diálogos."""
    t = get(name)
    c = {k: QColor(v) for k, v in t.items()}
    p = QPalette()
    roles = {
        QPalette.Window: "window", QPalette.WindowText: "text", QPalette.Base: "base",
        QPalette.AlternateBase: "card", QPalette.Text: "text", QPalette.Button: "button",
        QPalette.ButtonText: "text", QPalette.Highlight: "highlight",
        QPalette.HighlightedText: "hl_text", QPalette.ToolTipBase: "button",
        QPalette.ToolTipText: "text", QPalette.PlaceholderText: "hint", QPalette.Link: "cyan",
    }
    for role, key in roles.items():
        p.setColor(role, c[key])
    for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
        p.setColor(QPalette.Disabled, role, c["muted"])
    app.setPalette(p)
    app.setStyleSheet(f"""
        QWidget {{ color:{t['text']}; font-family:'Segoe UI'; font-size:10pt; }}
        QMainWindow, QDialog {{ background:{t['window']}; }}
        QWidget#stationCardsHost, QScrollArea {{ background:transparent; border:0; }}
        QLabel#appBrand {{ color:{t['big']}; font-size:25px; font-weight:800; padding:1px 0 0 0; }}
        QLabel#brandSubtitle {{ color:{t['cyan']}; font-size:8px; font-weight:800; letter-spacing:1.2px; }}
        QLabel#sectionTitle {{ color:{t['big']}; font-size:17px; font-weight:850; letter-spacing:1.1px; }}
        QLabel#sectionSubtitle {{ color:{t['hint']}; font-size:9pt; }}
        QFrame#brandRule, QFrame#sectionRule {{ background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {t['highlight']},stop:0.55 {t['violet']},stop:1 {t['cyan']}); border:0; }}
        QFrame#emptyState {{ background:rgba(30,55,100,0.18); border:1px dashed {t['border']}; border-radius:14px; }}
        QLabel#emptyStateTitle {{ color:{t['big']}; font-size:16px; font-weight:800; }}
        QLabel#emptyStateNote {{ color:{t['hint']}; font-size:10pt; }}
        QLabel#cap, QLabel#hint, QLabel#stationMeta {{ color:{t['hint']}; }}
        QLabel#big {{ color:{t['big']}; font-size:20px; font-weight:800; }}
        QFrame#card, QGroupBox {{ background:{t['card']}; border:1px solid {t['border']}; border-radius:11px; }}
        QGroupBox {{ margin-top:13px; padding-top:10px; }}
        QGroupBox::title {{ subcontrol-origin:margin; left:12px; padding:0 6px; color:{t['cyan']}; font-weight:750; }}
        QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox, QListWidget, QTableWidget {{
            background:{t['base']}; color:{t['text']}; border:1px solid {t['border']}; border-radius:7px; padding:6px;
            selection-background-color:{t['highlight']}; selection-color:{t['hl_text']};
        }}
        QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border:1px solid {t['cyan']}; }}
        QComboBox QAbstractItemView {{ background:{t['base']}; color:{t['text']}; selection-background-color:{t['highlight']}; selection-color:{t['hl_text']}; border:1px solid {t['border']}; }}
        QHeaderView::section {{ background:{t['button']}; color:{t['text']}; border:0; padding:7px; font-weight:700; }}
        QPushButton {{ background:{t['button']}; color:{t['text']}; border:1px solid {t['border']}; border-radius:8px; padding:7px 12px; min-height:25px; }}
        QPushButton:hover {{ background:{t['highlight']}; color:{t['hl_text']}; border-color:{t['cyan']}; }}
        QPushButton:pressed {{ background:{t['violet']}; color:#FFFFFF; padding-top:9px; padding-bottom:5px; }}
        QPushButton:checked {{ background:{t['highlight']}; color:{t['hl_text']}; border:1px solid {t['cyan']}; }}
        QPushButton:disabled {{ color:{t['muted']}; background:{t['card']}; }}
        QPushButton#mainNavButton {{ border-radius:10px; padding:9px 15px; min-height:30px; font-weight:750; }}
        QPushButton#addStationButton {{ background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {t['highlight']},stop:1 {t['violet']}); color:#FFFFFF; border:1px solid {t['cyan']}; border-radius:10px; padding:10px 18px; min-height:34px; font-weight:850; }}
        QPushButton#addStationButton:hover {{ background:{t['violet']}; border:1px solid #FFFFFF; }}
        QTabWidget::pane {{ background:{t['card']}; border:1px solid {t['border']}; border-radius:8px; }}
        QTabBar::tab {{ background:{t['button']}; color:{t['text']}; border:1px solid {t['border']}; padding:8px 11px; margin-right:3px; border-top-left-radius:6px; border-top-right-radius:6px; }}
        QTabBar::tab:selected {{ background:{t['highlight']}; color:{t['hl_text']}; border-color:{t['cyan']}; font-weight:800; }}
        QTabBar::tab:hover:!selected {{ background:{t['card']}; }}
        QCheckBox::indicator, QRadioButton::indicator {{ width:15px; height:15px; border:1px solid {t['hint']}; border-radius:4px; background:{t['base']}; }}
        QCheckBox::indicator:checked, QRadioButton::indicator:checked {{ background:{t['highlight']}; border:1px solid {t['cyan']}; }}
        QSlider::groove:horizontal {{ height:7px; background:{t['meter_bg']}; border:1px solid {t['border']}; border-radius:4px; }}
        QSlider::sub-page:horizontal {{ background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {t['highlight']},stop:1 {t['violet']}); border-radius:4px; }}
        QSlider::handle:horizontal {{ background:{t['big']}; border:2px solid {t['cyan']}; width:17px; margin:-7px 0; border-radius:5px; }}
        QProgressBar {{ background:{t['meter_bg']}; color:{t['text']}; border:1px solid {t['border']}; border-radius:5px; text-align:center; }}
        QMenu {{ background:{t['card']}; color:{t['text']}; border:1px solid {t['border']}; }}
        QMenu::item:selected {{ background:{t['highlight']}; color:{t['hl_text']}; }}
        QToolTip {{ background:{t['button']}; color:{t['text']}; border:1px solid {t['cyan']}; padding:5px; }}
        QScrollBar:vertical {{ background:{t['base']}; width:12px; margin:0; }}
        QScrollBar::handle:vertical {{ background:{t['button']}; min-height:26px; border-radius:5px; }}
        QScrollBar::handle:vertical:hover {{ background:{t['highlight']}; }}
        QSplitter::handle {{ background:{t['border']}; }}
        QStatusBar {{ background:{t['base']}; color:{t['hint']}; border-top:1px solid {t['border']}; }}
        QLabel {{ selection-background-color:{t['highlight']}; selection-color:{t['hl_text']}; }}
    """)
    return t
