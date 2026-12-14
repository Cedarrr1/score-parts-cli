"""Shared mouse and keyboard interaction for score previews."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QGraphicsScene, QGraphicsView, QSpinBox, QToolButton


class PageNumber(QSpinBox):
    def stepBy(self, steps):
        self.setValue(self.value() - steps)


class ScoreView(QGraphicsView):
    turn = Signal(int)

    def __init__(self):
        super().__init__()
        scene = QGraphicsScene(self)
        self.setScene(scene)
        self.sheet = scene.addPixmap(QPixmap())
        self.sheet.setTransformationMode(Qt.SmoothTransformation)
        self.message = scene.addText("")
        self.setBackgroundBrush(QColor("#e3e7e5"))
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.zoom = 1.0
        self.wheel_remainder = 0
        self.setToolTip("滚轮上下阅读 · Ctrl + 滚轮缩放 · 左键拖动 · 双击恢复整页")

    def pixmap(self):
        return self.sheet.pixmap()

    def setPixmap(self, pixmap):
        self.message.hide()
        self.sheet.setPixmap(pixmap)
        self.setSceneRect(self.sheet.boundingRect())
        self.apply_zoom()
        self.verticalScrollBar().setValue(0)

    def setText(self, text):
        self.sheet.setPixmap(QPixmap())
        self.message.setPlainText(text)
        self.message.show()
        self.setSceneRect(self.message.boundingRect())
        self.zoom = 1.0
        self.resetTransform()

    def apply_zoom(self):
        rect = self.sheet.boundingRect()
        if rect.isEmpty():
            return
        size = self.contentsRect().size()
        factor = max(0.01, min((size.width()-6)/rect.width(), (size.height()-6)/rect.height()))
        transform = self.transform()
        transform.reset()
        transform.scale(factor*self.zoom, factor*self.zoom)
        self.setTransform(transform)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.apply_zoom()

    def zoom_by(self, multiplier):
        self.zoom = max(1.0, min(8.0, self.zoom * multiplier))
        self.apply_zoom()

    def fit_page(self):
        self.zoom = 1.0
        self.apply_zoom()

    def mouseDoubleClickEvent(self, event):
        self.fit_page()
        event.accept()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Down, Qt.Key_PageDown, Qt.Key_Up, Qt.Key_PageUp):
            self.turn.emit(1 if event.key() in (Qt.Key_Down, Qt.Key_PageDown) else -1)
            event.accept()
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event):
        pixels = event.pixelDelta().y()
        angle = event.angleDelta().y()
        delta = pixels or angle
        if not delta:
            return super().wheelEvent(event)
        event.accept()
        if event.modifiers() & Qt.ControlModifier:
            self.zoom_by(1.25 ** (max(-480, min(480, delta)) / 120))
            return
        bar = self.verticalScrollBar()
        direction = 1 if delta < 0 else -1
        if (direction > 0 and bar.value() < bar.maximum()) or (direction < 0 and bar.value() > 0):
            bar.setValue(bar.value() - (pixels or round(angle * 0.8)))
            self.wheel_remainder = 0
            return
        if self.wheel_remainder * delta < 0:
            self.wheel_remainder = 0
        self.wheel_remainder += delta
        if abs(self.wheel_remainder) >= (50 if pixels else 120):
            self.wheel_remainder = 0
            if self.page_number.minimum() <= self.page_number.value() + direction <= self.page_number.maximum():
                self.turn.emit(direction)
                bar.setValue(bar.minimum() if direction > 0 else bar.maximum())

    def add_navigation(self, row, number):
        self.page_number = number
        number.setButtonSymbols(QSpinBox.NoButtons)
        number.setKeyboardTracking(False)
        number.setToolTip("输入页码跳转")
        self.turn.connect(lambda step: number.setValue(number.value() + step))

        def button(label, tip, action):
            control = QToolButton()
            control.setText(label)
            control.setToolTip(tip)
            control.setAccessibleName(tip)
            control.clicked.connect(action)
            row.addWidget(control)
            return control

        previous = button("↑", "上一页", lambda: self.turn.emit(-1))
        row.addWidget(number)
        following = button("↓", "下一页", lambda: self.turn.emit(1))
        def update_buttons():
            previous.setEnabled(number.value() > number.minimum())
            following.setEnabled(number.value() < number.maximum())
        number.valueChanged.connect(update_buttons)
        # Ranges may change while loading a new part with the same page number.
        self.scene().changed.connect(update_buttons)
        update_buttons()
        button("−", "缩小谱面", lambda: self.zoom_by(0.8))
        button("+", "放大谱面", lambda: self.zoom_by(1.25))
        button("整页", "适配整页", self.fit_page)
