from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from score_parts.memory_core import Memory
from score_parts.batch import _write_manifest


class TestTemporal(TestCase):
    def test_dialog_ticket(self):
        from PySide6.QtWidgets import QApplication
        from score_parts.layout_dialog import LayoutDialog, Search
        from score_parts.investigation import digest
        app=QApplication.instance() or QApplication(["test","-platform","offscreen"])
        with TemporaryDirectory() as tmp, patch.object(Search,"start"):
            d=Path(tmp)
            pdf=d/"part.pdf"
            pdf.write_bytes(b"test")
            dialog=LayoutDialog(None,d,None,{},dict(id="P1",name="viola"))
            part=dict(id="P1",pages=2,file=pdf.name,layout_metrics=dict(pdf_sha256=digest(pdf)))
            dialog.rows=[dict(part=part,pages=2,staff_mm=5,rest=2)]
            dialog.failures=[]
            dialog.refresh()
            dialog.adopt.click()
            path=d/"out.pdf"
            dialog.controller.commit(dialog.ticket,d,lambda file:file.replace(path))
            self.assertEqual(path.read_bytes(),b"test")
            self.assertEqual(dialog.controller.commit(dialog.ticket,d,None),path)
            dialog.close()

    def test_replay(self):
        m=Memory()
        source=m.append("A","pages","3")
        derived=m.append("A","candidate","x",[source])
        m.append("A","preview","p",[derived])
        m.append("B","pages","2")
        m.append("A","pages","4")
        self.assertEqual(len(m.resolve_state("A",3)),3)
        self.assertEqual(list(m.resolve_state("A")),["pages"])
        self.assertEqual(m.resolve_state("B")["pages"].value,"2")
        m.invalidate("A","pages")
        self.assertFalse(m.resolve_state("A"))
        self.assertEqual([e.value for e in m.trace(6)],["","4","3"])

    def test_bad_dependency(self):
        m=Memory()
        source=m.append("A","pages","3")
        for scope in ("A","B"):
            with self.assertRaises(ValueError):
                m.append(scope,"pages","4",[source])
            self.assertTrue(m.valid(source))
            self.assertEqual(m.revision,1)

    def test_atomic_manifest(self):
        with TemporaryDirectory() as tmp:
            d=Path(tmp)
            _write_manifest(d,dict(old=True))
            old=(d/"manifest.json").read_bytes()
            with patch.object(Path,"replace",side_effect=OSError("interrupted")):
                with self.assertRaises(OSError):
                    _write_manifest(d,dict(old=False))
            self.assertEqual(old,(d/"manifest.json").read_bytes())
            self.assertEqual(len(list(d.iterdir())),1)

