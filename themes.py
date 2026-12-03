"""Temas de cores do programa (todos com cores que combinam entre si)."""
from PySide6.QtGui import QColor, QPalette

DEFAULT_THEME = "Escuro (padrão)"

# window = fundo; base = campos de texto/listas; card = painel de estatísticas; hint = texto secundário
THEMES = {
    "Escuro (padrão)": dict(window="#1e222c", base="#161921", text="#e6e9f0", button="#2d3342", highlight="#3478f6",
                            hl_text="#ffffff", card="#1e2430", hint="#8ea0b8", border="#3a4152", meter_bg="#262a34",
                            big="#ffffff", good="#2ecc71", warn="#f39c12", bad="#e74c3c", muted="#95a5a6"),
    "Claro": dict(window="#f1f4f9", base="#ffffff", text="#1d2433", button="#e1e7f0", highlight="#2563eb",
                  hl_text="#ffffff", card="#ffffff", hint="#5b6b84", border="#c4cddb", meter_bg="#d9dfe9",
                  big="#0f172a", good="#15803d", warn="#b45309", bad="#c0392b", muted="#6b7280"),
    "Azul-noite": dict(window="#0f1a2e", base="#0b1424", text="#dbe7ff", button="#1b2c4a", highlight="#38bdf8",
                       hl_text="#04121f", card="#14233d", hint="#7f9cc7", border="#27406b", meter_bg="#16253f",
                       big="#eaf3ff", good="#34d399", warn="#fbbf24", bad="#f87171", muted="#7f9cc7"),
    "Esmeralda": dict(window="#10211c", base="#0c1815", text="#dff5ec", button="#1b3a31", highlight="#34d399",
                      hl_text="#04130d", card="#16302a", hint="#86b5a6", border="#2a5547", meter_bg="#16302a",
                      big="#effff8", good="#4ade80", warn="#fbbf24", bad="#f87171", muted="#86b5a6"),
    "Violeta": dict(window="#1c1630", base="#150f26", text="#ece6ff", button="#2d2350", highlight="#a78bfa",
                    hl_text="#140d2b", card="#241b40", hint="#a595d1", border="#43357a", meter_bg="#2a2048",
                    big="#f6f2ff", good="#4ade80", warn="#fbbf24", bad="#fb7185", muted="#a595d1"),
    "Pôr do sol": dict(window="#2a1a1a", base="#201212", text="#ffeede", button="#43271f", highlight="#fb923c",
                       hl_text="#220e03", card="#36211c", hint="#d1a38f", border="#6a3b2c", meter_bg="#3a2420",
                       big="#fff6ec", good="#a3e635", warn="#fcd34d", bad="#fb7185", muted="#d1a38f"),
    "Alto contraste": dict(window="#000000", base="#000000", text="#ffffff", button="#1a1a1a", highlight="#ffd400",
                           hl_text="#000000", card="#0d0d0d", hint="#d0d0d0", border="#ffffff", meter_bg="#2a2a2a",
                           big="#ffd400", good="#00ff66", warn="#ffd400", bad="#ff5252", muted="#c0c0c0"),
}


def get(name):
    return THEMES.get(name, THEMES[DEFAULT_THEME])


def apply_theme(app, name):
    """Aplica a paleta e a folha de estilo a todo o programa. Devolve o dicionário de cores."""
    t = get(name)
    c = {k: QColor(v) for k, v in t.items()}
    p = QPalette()
    p.setColor(QPalette.Window, c["window"])
    p.setColor(QPalette.WindowText, c["text"])
    p.setColor(QPalette.Base, c["base"])
    p.setColor(QPalette.AlternateBase, c["window"])
    p.setColor(QPalette.Text, c["text"])
    p.setColor(QPalette.Button, c["button"])
    p.setColor(QPalette.ButtonText, c["text"])
    p.setColor(QPalette.Highlight, c["highlight"])
    p.setColor(QPalette.HighlightedText, c["hl_text"])
    p.setColor(QPalette.ToolTipBase, c["button"])
    p.setColor(QPalette.ToolTipText, c["text"])
    p.setColor(QPalette.PlaceholderText, c["hint"])
    p.setColor(QPalette.Link, c["highlight"])
    p.setColor(QPalette.Disabled, QPalette.Text, c["muted"])
    p.setColor(QPalette.Disabled, QPalette.ButtonText, c["muted"])
    p.setColor(QPalette.Disabled, QPalette.WindowText, c["muted"])
    app.setPalette(p)
    app.setStyleSheet(f"""
        QFrame#card {{ background:{t['card']}; border-radius:10px; }}
        QLabel#cap {{ color:{t['hint']}; font-size:11px; }}
        QLabel#big {{ color:{t['big']}; font-size:34px; font-weight:700; }}
        QLabel#state {{ font-size:15px; font-weight:600; }}
        QLabel#hint {{ color:{t['hint']}; }}
        QGroupBox {{ border:1px solid {t['border']}; border-radius:6px; margin-top:12px; padding-top:8px; }}
        QGroupBox::title {{ subcontrol-origin: margin; left:10px; padding:0 4px; }}
        QTabWidget::pane {{ border:1px solid {t['border']}; border-radius:4px; }}
        QHeaderView::section {{ background:{t['button']}; color:{t['text']}; border:0; padding:5px; }}
        QTableWidget {{ gridline-color:{t['border']}; }}
        QScrollArea {{ background:transparent; border:0; }}
        QPushButton {{ padding:5px 10px; }}
        QSplitter::handle:vertical {{ background:{t['border']}; margin:3px 40px; border-radius:3px; }}
        QSplitter::handle:vertical:hover {{ background:{t['highlight']}; }}
    """)
    return t
