"""Side-by-side review anchored to the same source measure."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QVBoxLayout

from .score_view import PageNumber, ScoreView
from .quality import render_page_png

KEEP_ORIGINAL = 2


def compare_candidate(parent, directory, original, candidate):
    impact = candidate.get("impact")
    dialog = QDialog(parent)
    dialog.resize(1000, 700)
    dialog.setWindowTitle(original["name"])
    form = QVBoxLayout(dialog)
    if impact:
        changed = "、".join(map(str, impact["changed_pages"]))
        form.addWidget(QLabel(f"目标小节 {impact['printed'] or impact['measure']}（源谱序号 {impact['measure']}）"
                              f" · 已核对全部小节与页界 · 谱面变化页 {changed}"))
    columns = QHBoxLayout()
    form.addLayout(columns)
    for title, part in [("当前版", original), ("候选版", candidate)]:
        column = QVBoxLayout()
        columns.addLayout(column)
        column.addWidget(QLabel(f"{title} · {part['pages']} 页"))
        nav = QHBoxLayout()
        column.addLayout(nav)
        pages = PageNumber()
        pages.setRange(1, part["pages"])
        pages.setSuffix(f" / {part['pages']}")
        label = ScoreView()
        label.add_navigation(nav, pages)
        column.addWidget(label, 1)
        position = impact["original" if title == "当前版" else "candidate"] if impact else {}
        def show(page, target=label, pdf=directory / part["file"], anchor=position):
            pixmap = QPixmap()
            pixmap.loadFromData(render_page_png(pdf, page, width=1800))
            if page == anchor.get("page") and anchor.get("region"):
                x, y, right, bottom = [round(v * size) for v, size in zip(
                    anchor["region"], (pixmap.width(), pixmap.height()) * 2)]
                painter = QPainter(pixmap)
                painter.setPen(QPen(QColor("#d84b18"), 2))
                painter.drawRect(x, y, right - x, bottom - y)
                painter.end()
            target.setPixmap(pixmap)
        if position:
            column.addWidget(QLabel(f"目标位置：第 {position['page']} 页，第 {position['system']} 谱行"))
            pages.setValue(position["page"])
        show(pages.value())
        pages.valueChanged.connect(show)
    for issue in candidate.get("findings", []):
        form.addWidget(QLabel(issue.get("message", "")))
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText("采用此候选")
    buttons.button(QDialogButtonBox.Cancel).setText("保留当前版")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(lambda: dialog.done(KEEP_ORIGINAL))
    form.addWidget(buttons)
    return dialog.exec()
