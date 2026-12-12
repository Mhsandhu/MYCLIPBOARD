import os
import unittest
from time import time_ns

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from myclipboard.records import Entry
from myclipboard.ui.popup import Popup
from myclipboard.ui.theme import apply_theme


class ReaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.popup = p = Popup(QIcon(), apply_theme(self.app, "Dark"), lambda _: None)
        self.addCleanup(p.close)
        self.requests = []
        self.actions = []
        p.preview_requested.connect(lambda *args: self.requests.append(args))
        p.item_requested.connect(lambda *args: self.actions.append(args))
        p.search.setText("match")
        p.set_entries([Entry(i, "text", "match", time_ns(), False, None, 0, 0) for i in range(1, 31)])
        p.show()
        QTest.qWait(30)

    def click_arrow(self, row):
        p = self.popup
        QTest.qWait(30)
        index = p.model.index(row)
        pos = p.delegate.expand_rect(p.view.visualRect(index), index).center()
        QTest.mouseClick(p.viewport, Qt.LeftButton, pos=pos)
        QTest.qWait(30)

    def test_inline_toggle(self):
        p = self.popup
        original = p.geometry()
        first, second = p.model.index(0), p.model.index(1)
        y = p.view.visualRect(second).top()
        self.click_arrow(0)
        self.assertEqual(self.actions, [])
        identity, ticket = self.requests.pop()
        self.assertEqual(identity, 1)
        text = "match\n<plain>\t\U0001f4cb" + "x" * 33000 + "end"
        p.display_text(ticket, text, None)
        QTest.qWait(30)
        self.assertEqual(p.delegate.body.toPlainText(), text)
        self.assertTrue(p.delegate.body.isVisible())
        self.assertTrue(p.view.visualRect(first).contains(p.delegate.body.geometry()))
        self.assertGreater(p.view.visualRect(second).top(), y)
        self.assertEqual(p.geometry(), original)
        self.click_arrow(0)
        self.assertIsNone(p.delegate.expanded)
        self.assertEqual(p.view.visualRect(second).top(), y)
        self.assertEqual(self.actions, [])

    def test_older_item_stays_visible(self):
        p = self.popup
        index = p.model.index(28)
        p.view.scrollTo(index)
        self.click_arrow(28)
        p.display_text(self.requests.pop()[1], "line\n" * 100, None)
        QTest.qWait(50)
        self.assertTrue(p.viewport.rect().contains(p.delegate.body.geometry()))
        self.assertGreater(p.delegate.body.verticalScrollBar().maximum(), 0)
        self.click_arrow(28)
        self.assertIsNone(p.delegate.expanded)

    def test_switch_and_stale_results(self):
        p = self.popup
        p.search.setFocus()
        QTest.keyClick(p.search, Qt.Key_E, Qt.ControlModifier)
        ticket = self.requests.pop()[1]
        self.click_arrow(1)
        p.display_text(ticket, "late", None)
        self.assertEqual(p.delegate.body.toPlainText(), "")
        self.assertEqual(p.delegate.expanded, 2)
        p.display_text(self.requests.pop()[1], "hello", None)
        p.delegate.body.setFocus()
        QTest.keyClick(p.delegate.body, Qt.Key_Escape)
        self.assertIsNone(p.delegate.expanded)
        QTest.qWait(30)
        self.assertEqual(p.search.text(), "match")
        QTest.mouseClick(p.viewport, Qt.LeftButton, pos=p.view.visualRect(p.model.index(0)).center())
        self.assertEqual(self.actions, [(1, False)])
        self.click_arrow(0)
        p.hide()
        self.assertIsNone(p.delegate.expanded)



