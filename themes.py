"""Temas de cores do programa (todos com cores que combinam entre si)."""
from PySide6.QtGui import QColor, QPalette

DEFAULT_THEME = "Escuro (padrão)"

# window = fundo; base = campos de texto/listas; card = painel de estatísticas; hint = texto secundário
THEMES = {
    "Escuro (padrão)": dict(window="#202124", base="#202124", text="#e8eaed", button="#3a3b40", highlight="#4388d8",
                            hl_text="#ffffff", card="#292a2e", hint="#aeb0b5", border="#3b3c40", meter_bg="#17181a",
                            big="#ffffff", good="#27c65b", warn="#f0b323", bad="#e34b43", muted="#9da0a6"),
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


THEMES.update({
    "Grafite": dict(window="#202124", base="#17181a", text="#e8eaed", button="#34363a", highlight="#8ab4f8",
                    hl_text="#0b1d3a", card="#2a2b2f", hint="#9aa0a6", border="#45484d", meter_bg="#2f3135",
                    big="#ffffff", good="#81c995", warn="#fdd663", bad="#f28b82", muted="#9aa0a6"),
    "Oceano": dict(window="#0b2230", base="#071a26", text="#d6eef7", button="#14394f", highlight="#22d3ee",
                   hl_text="#031a22", card="#102f42", hint="#7fb5c9", border="#1f5673", meter_bg="#123246",
                   big="#effbff", good="#5eead4", warn="#fbbf24", bad="#fb7185", muted="#7fb5c9"),
    "Floresta": dict(window="#14231a", base="#0e1a13", text="#e0f0e4", button="#223d2c", highlight="#86efac",
                     hl_text="#06210f", card="#1b3224", hint="#8fb89d", border="#2f5a40", meter_bg="#1f3a29",
                     big="#f3fff6", good="#a3e635", warn="#fcd34d", bad="#fda4af", muted="#8fb89d"),
    "Magenta Neon": dict(window="#1a0f1f", base="#120a16", text="#f7e6fb", button="#33203d", highlight="#f472b6",
                         hl_text="#2a0820", card="#26172e", hint="#c39bd0", border="#55336a", meter_bg="#2e1c37",
                         big="#fff0fb", good="#5eead4", warn="#fde047", bad="#fb7185", muted="#c39bd0"),
    "Dourado": dict(window="#17140d", base="#100e08", text="#f3ead2", button="#332c18", highlight="#facc15",
                    hl_text="#241c02", card="#221e12", hint="#c2b27a", border="#5a4e25", meter_bg="#2a2415",
                    big="#fff8e1", good="#a3e635", warn="#fbbf24", bad="#f87171", muted="#c2b27a"),
    "Carvão e Laranja": dict(window="#1c1c1c", base="#121212", text="#f0f0f0", button="#333333", highlight="#ff8a3d",
                             hl_text="#241000", card="#262626", hint="#a8a8a8", border="#4a4a4a", meter_bg="#2d2d2d",
                             big="#ffffff", good="#7ddc6b", warn="#ffc247", bad="#ff6b6b", muted="#a8a8a8"),
    "Café": dict(window="#241a14", base="#1a120d", text="#f2e6dc", button="#42312a", highlight="#e0a96d",
                 hl_text="#2a1706", card="#2e221b", hint="#bfa38d", border="#5e4636", meter_bg="#36281f",
                 big="#fff4e8", good="#9ae6a0", warn="#f6c453", bad="#f08a7a", muted="#bfa38d"),
    "Vinho": dict(window="#25101a", base="#1b0a12", text="#fbe7ee", button="#44202f", highlight="#e11d48",
                  hl_text="#ffffff", card="#331926", hint="#d4a0b3", border="#6a3047", meter_bg="#3b1d2b",
                  big="#fff1f5", good="#86efac", warn="#fcd34d", bad="#fda4af", muted="#d4a0b3"),
    "Menta (claro)": dict(window="#eef7f2", base="#ffffff", text="#12302a", button="#d6eadf", highlight="#0b7f5f",
                          hl_text="#ffffff", card="#ffffff", hint="#4f7064", border="#b6d3c6", meter_bg="#d3e6dc",
                          big="#06241c", good="#15803d", warn="#b45309", bad="#b91c1c", muted="#5b7a6d"),
    "Lavanda (claro)": dict(window="#f4f1fb", base="#ffffff", text="#251b3f", button="#e4dcf6", highlight="#6d4bd6",
                            hl_text="#ffffff", card="#ffffff", hint="#6a5c8c", border="#cdc2e6", meter_bg="#e0d8f2",
                            big="#1a1230", good="#15803d", warn="#b45309", bad="#be123c", muted="#6f6291"),
    "Areia (claro)": dict(window="#f8f3ea", base="#fffdf8", text="#33291a", button="#ece0c8", highlight="#c2570c",
                          hl_text="#ffffff", card="#fffdf8", hint="#7a6a4f", border="#d9c9a8", meter_bg="#e8dcc2",
                          big="#241a0b", good="#3f7d20", warn="#a16207", bad="#b91c1c", muted="#7f7156"),
    "Céu (claro)": dict(window="#eef5fc", base="#ffffff", text="#10243a", button="#d9e7f6", highlight="#1d6fd1",
                        hl_text="#ffffff", card="#ffffff", hint="#51708f", border="#bcd0e6", meter_bg="#d5e3f2",
                        big="#0a1b2e", good="#15803d", warn="#b45309", bad="#c0392b", muted="#5d7a99"),
})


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
        QSplitter::handle:vertical {{ background:{t['border']}; margin:0px 10px; border-radius:5px; min-height:10px; }}
        QSplitter::handle:vertical:hover {{ background:{t['highlight']}; }}
    """)
    return t
