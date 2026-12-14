from dataclasses import replace
from unittest import TestCase
from score_parts.execution import Execution, FieldStore, Revision, walk


class ExecutionTest(TestCase):
    def test_origin_undo_with_same_value(self):
        store = FieldStore({"x": 1}, {"x": "first"})
        store.update({"x": 1}, {"x": "second"})
        self.assertEqual(store.bindings(), {"x": "second"})
        self.assertEqual(store.revert("x"), 1)
        self.assertEqual(store.bindings(), {"x": "first"})

    def test_graph_missing_or_cycle(self):
        for parent in ("missing", "1"):
            with self.assertRaises(ValueError):
                list(walk("1", {"1":parent}.get, lambda node:node))

    def test_same_revision_wrong_session(self):
        a, b = Execution(), Execution()
        token = a.issue(Revision())
        b.issue(Revision())
        with self.assertRaises(ValueError):
            b.execute(token, lambda t:t, self.fail)

    def test_reentrant_edit_in_verify(self):
        controller = Execution()
        token = controller.issue(Revision())
        with self.assertRaises(ValueError):
            controller.execute(token, lambda _:controller.draft("changed"), self.fail)

    def test_failed_commit_expires_and_retry_idempotent(self):
        ctl = Execution()
        old = ctl.issue(Revision())
        with self.assertRaises(OSError):
            ctl.execute(old, lambda t:t, lambda _: (_ for _ in ()).throw(OSError()))
        with self.assertRaises(ValueError):
            ctl.issue(old)
        fresh = ctl.issue(replace(old, revision=ctl.revision))
        self.assertEqual(ctl.execute(fresh, lambda t:t, lambda _:"ok"), "ok")
        self.assertEqual(ctl.execute(fresh, self.fail, self.fail), "ok")

