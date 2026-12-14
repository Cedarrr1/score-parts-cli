"""Offscreen desktop smoke test on a real work, with isolated output."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from PySide6.QtWidgets import QApplication
from score_parts.engine import inspect_score
from score_parts.investigation import digest
from score_parts.layout_dialog import LayoutDialog


def main():
    app = QApplication.instance() or QApplication(["smoke", "-platform", "offscreen"])
    root = Path("output/g7f")
    work = json.loads((root / "works.json").read_text(encoding="utf-8"))[0]
    source = root / work["id"] / "source.musicxml"
    assert digest(source) == work["sha"]
    score = dict(source_sha256=work["sha"], title=inspect_score(source)["title"])
    part = dict(name=work["pid"], id=work["pid"], file="part.pdf", expected_measures=work["bars"])
    with TemporaryDirectory() as tmp:
        d = Path(tmp)
        dialog = LayoutDialog(None, d, source, score, part)
        dialog.search.wait()
        app.processEvents()
        assert dialog.choices, dialog.status.text()
        dialog.feedback.setText("省纸优先")
        dialog.update_preferences()
        assert dialog.preferences().priority == "省纸", dialog.status.text()
        cap = dialog.choices[0]["pages"]
        dialog.fields["pages"].setValue(cap)
        dialog.fields["fallback_pages"].setValue(cap + 1)
        dialog.feedback.setText("撤销备用页数")
        dialog.update_preferences()
        assert dialog.grant is None and dialog.adopt.isEnabled(), dialog.status.text()
        dialog.adopt.click()
        chosen = dialog.selected()
        out = dialog.controller.commit(dialog.ticket, d, lambda file: file.replace(d / "accepted.pdf"))
        assert digest(out) == chosen["layout_metrics"]["pdf_sha256"]
        result = dict(work=work["id"], candidates=len(dialog.rows), failures=dialog.failures,
                      pages=chosen["pages"], sha=digest(out), **dialog.controller.manifest_fields())
        dest = Path("output/g12")
        dest.mkdir(exist_ok=True)
        (dest / "desktop.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(work["id"], len(dialog.rows), "candidates,", chosen["pages"], "pages, file verified")
        dialog.close()


if __name__ == "__main__":
    main()

