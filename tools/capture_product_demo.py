"""Capture the real desktop workflow offscreen using an original demo score.

No product source is modified, no model is called, and QSettings is isolated.
The screenshots are actual Qt widget captures, not reconstructed UI mockups.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs" / "demo-assets"
ASSETS.mkdir(parents=True, exist_ok=True)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_SCALE_FACTOR"] = "1"
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QSettings, QThread, QTimer, Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from score_parts.batch import read_manifest
from score_parts.desktop import MainWindow
from score_parts.quality import render_page_png


def create_score(path: Path) -> None:
    root = ET.Element("score-partwise", version="4.0")
    work = ET.SubElement(root, "work")
    ET.SubElement(work, "work-title").text = "Rehearsal Study"
    ident = ET.SubElement(root, "identification")
    ET.SubElement(ident, "creator", type="composer").text = "Original demonstration fixture"
    parts = [
        ("P1", "Violin I", "G", "2", 5, 41),
        ("P2", "Violin II", "G", "2", 4, 41),
        ("P3", "Viola", "C", "3", 4, 42),
        ("P4", "Violoncello", "F", "4", 3, 43),
    ]
    listing = ET.SubElement(root, "part-list")
    for pid, name, sign, line, octave, program in parts:
        sp = ET.SubElement(listing, "score-part", id=pid)
        ET.SubElement(sp, "part-name").text = name
        ET.SubElement(sp, "part-abbreviation").text = name[:8]
        instrument = ET.SubElement(sp, "score-instrument", id=pid + "I")
        ET.SubElement(instrument, "instrument-name").text = name
        midi = ET.SubElement(sp, "midi-instrument", id=pid + "I")
        ET.SubElement(midi, "midi-channel").text = pid[1:]
        ET.SubElement(midi, "midi-program").text = str(program)
    for part_index, (pid, name, sign, line, octave, _) in enumerate(parts):
        part = ET.SubElement(root, "part", id=pid)
        for number in range(1, 53):
            measure = ET.SubElement(part, "measure", number=str(number))
            if number == 1:
                attr = ET.SubElement(measure, "attributes")
                ET.SubElement(attr, "divisions").text = "2"
                ET.SubElement(ET.SubElement(attr, "key"), "fifths").text = "0"
                meter = ET.SubElement(attr, "time")
                ET.SubElement(meter, "beats").text = "4"
                ET.SubElement(meter, "beat-type").text = "4"
                clef = ET.SubElement(attr, "clef")
                ET.SubElement(clef, "sign").text = sign
                ET.SubElement(clef, "line").text = line
                direction = ET.SubElement(measure, "direction", placement="above")
                ET.SubElement(ET.SubElement(direction, "direction-type"), "words").text = "Allegretto - demonstration score"
                ET.SubElement(direction, "sound", tempo="108")
            if number in (1, 25, 49, 73):
                direction = ET.SubElement(measure, "direction", placement="below")
                dynamic = ET.SubElement(ET.SubElement(direction, "direction-type"), "dynamics")
                ET.SubElement(dynamic, "mf" if number in (1, 49) else "p")
            for k in range(8):
                note = ET.SubElement(measure, "note")
                if number % 12 == 0 and k >= 4:
                    ET.SubElement(note, "rest")
                else:
                    pitch = ET.SubElement(note, "pitch")
                    ET.SubElement(pitch, "step").text = "CDEFGAB"[(number + k + part_index) % 7]
                    ET.SubElement(pitch, "octave").text = str(octave)
                ET.SubElement(note, "duration").text = "1"
                ET.SubElement(note, "type").text = "eighth"
                if note.find("rest") is None:
                    ET.SubElement(note, "beam", number="1").text = "begin" if k % 4 == 0 else "end" if k % 4 == 3 else "continue"
            if number == 52:
                ET.SubElement(ET.SubElement(measure, "barline", location="right"), "bar-style").text = "light-heavy"
    path.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))


def main() -> None:
    inputs = ASSETS / "inputs"
    inputs.mkdir(exist_ok=True)
    source = inputs / "rehearsal-study.musicxml"
    create_score(source)
    settings_dir = ASSETS / "isolated-settings"
    settings_dir.mkdir(exist_ok=True)
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(settings_dir))
    app = QApplication([])
    app.setStyle("Fusion")
    window = MainWindow()
    window.resize(1640, 1180)
    window.output_edit.setText(str(ASSETS / "run-output"))
    window.pattern_edit.setText("{title} - {part}")
    window.scale_spin.setValue(70)
    window.endpoint_edit.clear()
    window.token_edit.clear()
    window.settings.setValue("presets/排练交付 · A4", [str(ASSETS / "run-output"), "{title} - {part}", 70])
    window._refresh_presets()
    window.preset_combo.setCurrentText("排练交付 · A4")
    window._add_paths([source])
    window.import_tree.setColumnWidth(0, 950)
    window.show()
    app.processEvents()

    captures = []

    def capture(name: str) -> None:
        app.processEvents()
        path = ASSETS / name
        if not window.grab().save(str(path)):
            raise RuntimeError(f"Unable to save {path}")
        captures.append(name)

    capture("01_import_and_rules.png")
    window._run_batch()
    captured_progress = False

    def on_progress(_i, _n, message):
        nonlocal captured_progress
        if not captured_progress and "Violin" in message:
            capture("02_generating.png")
            captured_progress = True

    window.worker.progress.connect(on_progress)
    limit = time.monotonic() + 180
    while window.worker.isRunning():
        app.processEvents()
        if time.monotonic() > limit:
            raise RuntimeError("Demo conversion timed out")
        QThread.msleep(15)
    app.processEvents()
    if window.batch_dir is None:
        raise RuntimeError("No batch directory was produced")
    manifest = read_manifest(window.batch_dir)
    if any(score["status"] != "completed" for score in manifest["scores"]):
        raise RuntimeError(json.dumps(manifest, ensure_ascii=False))
    window.result_list.setCurrentRow(0)
    window.page_spin.setValue(1)
    app.processEvents()
    capture("03_results_and_preview.png")

    chosen = None
    for score in manifest["scores"]:
        for part in score["outputs"]:
            if part["findings"]:
                chosen = part
                break
        if chosen:
            break
    if chosen:
        for i in range(window.result_list.count()):
            if window.result_list.item(i).data(Qt.UserRole) == chosen["file"]:
                window.result_list.setCurrentRow(i)
                break
        window.findings_list.setCurrentRow(0)
    capture("04_quality_review.png")

    def confirm_demo_bundle():
        for widget in app.topLevelWidgets():
            if isinstance(widget, QMessageBox) and widget.isVisible():
                widget.grab().save(str(ASSETS / "05_review_confirmation_dialog.png"))
                captures.append("05_review_confirmation_dialog.png")
                button = widget.button(QMessageBox.Yes)
                if button is None:
                    raise RuntimeError("The real review confirmation has no Yes button")
                button.click()

    QTimer.singleShot(120, confirm_demo_bundle)
    window._bundle()
    app.processEvents()
    capture("06_delivery_created.png")
    final_manifest = read_manifest(window.batch_dir)
    if not final_manifest["reviewed"] or not (window.batch_dir / "delivery.zip").is_file():
        raise RuntimeError("The real review-and-bundle workflow did not complete")
    part = final_manifest["scores"][0]["outputs"][0]
    for page, label in ((1, "first"), (part["pages"], "last")):
        (ASSETS / f"generated_part_{label}.png").write_bytes(
            render_page_png(window.batch_dir / part["file"], page, width=1300)
        )
    summary = {
        "capture_method": "Real MainWindow and BatchWorker, QT_QPA_PLATFORM=offscreen, QWidget.grab",
        "fixture": "Original generated demonstration score, not a customer score",
        "title": "Rehearsal Study",
        "measures_per_part": 52,
        "online_ai_called": False,
        "source_code_modified": False,
        "isolated_settings": str(settings_dir.relative_to(ROOT)),
        "batch_dir": str(window.batch_dir.relative_to(ROOT)),
        "captures": captures,
        "output_parts": [{"name": p["name"], "pages": p["pages"], "findings": p["findings"]} for p in final_manifest["scores"][0]["outputs"]],
        "reviewed_flag": final_manifest["reviewed"],
        "review_note": "Automation accepted the real bundle confirmation for a synthetic demonstration only; this is not professional score certification.",
        "delivery_exists": (window.batch_dir / "delivery.zip").is_file(),
    }
    (ASSETS / "capture_evidence.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    window.close()
    app.processEvents()


if __name__ == "__main__":
    main()
