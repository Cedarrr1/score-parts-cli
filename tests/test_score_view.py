"""Interaction regression tests for all desktop score previews."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QPixmap, QWheelEvent
from PySide6.QtWidgets import QApplication, QHBoxLayout, QWidget

from score_parts.score_view import PageNumber, ScoreView


class ScoreViewTest(unittest.TestCase):
    def test_scroll_before_turning_and_stop_at_last_page(self):
        app = QApplication.instance() or QApplication([])
        host = QWidget()
        layout = QHBoxLayout(host)
        view = ScoreView()
        page = PageNumber()
        page.setRange(1, 2)
        view.add_navigation(layout, page)
        layout.addWidget(view)
        host.resize(800, 480)
        host.show()
        self.addCleanup(host.close)
        sheet = QPixmap(600, 800)
        sheet.fill(Qt.white)
        view.setPixmap(sheet)
        app.processEvents()

        def wheel(delta):
            point = view.viewport().rect().center()
            app.sendEvent(view.viewport(), QWheelEvent(
                QPointF(point), QPointF(view.viewport().mapToGlobal(point)), QPoint(), QPoint(0, delta),
                Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False))

        wheel(-120)
        self.assertEqual(page.value(), 2)
        wheel(120)
        self.assertEqual(page.value(), 1)
        view.zoom_by(3)
        bar = view.verticalScrollBar()
        bar.setValue(0)
        wheel(-120)
        self.assertGreater(bar.value(), 0)
        self.assertEqual(page.value(), 1)
        bar.setValue(bar.maximum())
        wheel(-120)
        self.assertEqual(page.value(), 2)
        self.assertEqual(bar.value(), 0)
        bar.setValue(bar.maximum())
        wheel(-120)
        self.assertEqual(bar.value(), bar.maximum())
