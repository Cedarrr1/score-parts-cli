import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from score_parts.task_memory import record, references, lineage, verify_dependencies
from score_parts.layout_task import bind


class VersionGraph(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.score={}
        self.parts=[]
        for i in range(5):
            file=f"{i}.pdf"
            (self.root/file).write_bytes(bytes([i]))
            self.parts.append(dict(id="viola",file=file,pages=2,
                                   layout_preferences=dict(staff=5,pages=2)))
        self.a=self.adopt(1)
        self.b=self.adopt(2,origins={"staff":self.a})
        self.c=self.adopt(3)
        self.d=self.adopt(4,parent_event=self.a,origins={"staff":self.b})
        self.score=json.loads(json.dumps(self.score))
        self.index={r["event"]:r for r in references(self.score,"viola")}

    def adopt(self,i,**kwargs):
        record(self.score,self.root,self.parts[i-1],self.parts[i],**kwargs)
        return self.score["task_graphs"]["viola"]["head"]

    def test_distinct_edges(self):
        self.assertEqual(list(self.index),[self.d,self.c,self.b,self.a])
        self.assertEqual(lineage(self.index,self.d),[self.d,self.a])
        self.assertEqual(lineage(self.index,self.d,"staff"),[self.d,self.b,self.a])
        self.assertEqual(bind(f"恢复#{self.d}的父版",list(self.index.values())).events,(self.a,))
        with self.assertRaises(ValueError):
            bind(f"恢复#{self.d}的上两级",list(self.index.values()))

    def test_indirect_file_change(self):
        (self.root/"1.pdf").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            verify_dependencies(self.root,self.index,{"staff":self.d},{"staff":5})

    def test_invalid_links(self):
        for target in (self.d,"missing"):
            self.index[self.a]["parent"]=target
            with self.assertRaises(ValueError):
                lineage(self.index,self.d)

    def test_undo_link(self):
        record(self.score,self.root,self.parts[4],self.parts[3],undo=True)
        self.assertEqual(next(references(self.score,"viola"))["parent"],self.c)

    def test_no_grant_or_wrong_value(self):
        for key in ("staff","fallback_pages"):
            with self.assertRaises(ValueError):
                verify_dependencies(self.root,self.index,{key:self.b},{key:9})

    def test_legacy(self):
        graph=self.score["task_graphs"]["viola"]
        graph["edges"]=[e for e in graph["edges"] if e[1]!="parent"]
        self.assertIsNone(next(references(self.score,"viola"))["parent"])

    def test_desktop_restore(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication
        from score_parts.layout_dialog import LayoutDialog, Search
        app=QApplication.instance() or QApplication(["test","-platform","offscreen"])
        folder=self.root/"session"
        folder.mkdir()
        with patch.object(Search,"start"):
            dlg=LayoutDialog(None,folder,None,self.score,dict(self.parts[4],name="Viola"))
            dlg.failures=[]
            dlg.feedback.setText(f"恢复#{self.d}的父版")
            dlg.update_preferences()
            file=dlg.selected()["file"]
            self.assertEqual(dlg.candidate_parents[file],self.a)
            self.assertEqual((folder/file).read_bytes(),(self.root/"1.pdf").read_bytes())
            self.index[self.a]["preferences"].update(pages=1,fallback_pages=2)
            dlg.feedback.setText(f"恢复#{self.a}")
            dlg.update_preferences()
            self.assertFalse(dlg.adopt.isEnabled())
            self.assertIn("旧授权",dlg.status.text())
            dlg.close()

