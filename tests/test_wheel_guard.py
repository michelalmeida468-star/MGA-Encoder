"""A roda do mouse rola a página; só muda o campo depois de clicar nele (sem filtro global de eventos)."""
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollArea, QVBoxLayout, QWidget  # noqa: E402

from widgets import Fader, WheelComboBox, WheelDoubleSpinBox, WheelSpinBox  # noqa: E402


def wheel(widget, delta=-120):
    ev = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, delta), Qt.NoButton,
                     Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(widget, ev)


class WheelGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_page(self, field):
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.addWidget(field)
        spacer = QWidget()
        spacer.setMinimumHeight(2000)                        # página bem mais alta que a janela: tem barra de rolagem
        lay.addWidget(spacer)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)
        scroll.resize(300, 200)
        scroll.show()
        self.app.processEvents()
        return scroll

    def test_unclicked_fields_scroll_the_page_instead_of_changing_value(self):
        combo = WheelComboBox()
        combo.addItems(["a", "b", "c"])
        for field, current in ((combo, lambda f: f.currentIndex()), (WheelSpinBox(), lambda f: f.value()),
                               (WheelDoubleSpinBox(), lambda f: f.value())):
            page = self.make_page(field)
            bar = page.verticalScrollBar()
            start = bar.value()
            wheel(field)
            self.app.processEvents()
            self.assertGreater(bar.value(), start, type(field).__name__)      # a página rolou
            self.assertEqual(current(field), 0, type(field).__name__)         # e o valor não mudou
            page.close()

    def test_clicked_field_uses_the_wheel_until_the_mouse_leaves(self):
        spin = WheelSpinBox()
        spin.setRange(0, 100)
        page = self.make_page(spin)
        QTest.mouseClick(spin, Qt.LeftButton)
        wheel(spin, 120)
        self.assertEqual(spin.value(), 1)
        from PySide6.QtCore import QEvent
        QApplication.sendEvent(spin, QEvent(QEvent.Leave))
        wheel(spin, 120)
        self.assertEqual(spin.value(), 1)                      # depois que o mouse sai, volta a rolar a página
        page.close()

    def test_fader_follows_the_same_rule(self):
        fader = Fader()
        page = self.make_page(fader)
        before = fader.value()
        wheel(fader, 120)
        self.assertEqual(fader.value(), before)                # sem clique, a roda não mexe no fader
        self.assertGreater(page.verticalScrollBar().value(), -1)
        QTest.mouseClick(fader, Qt.LeftButton, pos=QPoint(fader.width() // 2, fader.height() // 2))
        mid = fader.value()
        wheel(fader, 120)
        self.assertNotEqual(fader.value(), mid)                # depois de clicar, a roda ajusta
        page.close()

    def test_no_application_wide_python_event_filter(self):
        for name in ("app_gui.py", "main_ui.py", "main_stations.py", "dest_dialog.py", "ui_common.py", "main_vst.py"):
            src = (ROOT / name).read_text(encoding="utf-8")
            self.assertNotIn("QApplication.instance().installEventFilter", src, name)
            self.assertNotIn("WheelGuard(", src, name)


if __name__ == "__main__":
    unittest.main()
