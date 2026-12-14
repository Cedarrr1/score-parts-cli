import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from score_parts.task_memory import record, versions


class MemoryTests(unittest.TestCase):
    def test_roundtrip(self):
        with TemporaryDirectory() as tmp:
            batch = Path(tmp)
            score = {}
            old = dict(id="P1", file="old.pdf", pages=4)
            new = dict(id="P1", file="new.pdf", pages=5,
                       layout_preferences={"pages":5},
                       preference_history=[dict(request="五页", preferences={"pages":5})])
            for item in (old, new):
                (batch / item["file"]).write_bytes(item["file"].encode())
            record(score,batch,old,new)
            score = json.loads(json.dumps(score))
            record(score,batch,new,old,undo=True)
            history = list(versions(score,"P1"))
            self.assertEqual([row[2] for row in history], [{},{"pages":5}])
            self.assertFalse(list(versions(score,"P2")))
            new["preference_history"] = [dict(request="恢复", restored_event=history[1][0],
                                               preferences=history[1][2])]
            record(score,batch,old,new)
            self.assertIn("recalls", [edge[1] for edge in score["task_graphs"]["P1"]["edges"]])
            (batch/"old.pdf").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                record(score,batch,new,old,undo=True)

