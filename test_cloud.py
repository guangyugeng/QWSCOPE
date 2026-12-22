from cloud import Scope, Store, review
import unittest


a, b, c = [
    Scope(t, u, "agent", "same") for t, u in [("A", "U"), ("B", "U"), ("A", "V")]
]
old = "x" * 500


class Cases(unittest.TestCase):
    def setUp(self):
        self.s = Store()

    def test_partition(self):
        ref = self.s.stash(a, old)
        for scope in b, c:
            with self.assertRaises(KeyError):
                self.s.recover(scope, ref)

    def test_ticket(self):
        key = self.s.ask(a, "r", "read:1")
        for args in [(b, "r", "read:1"), (a, "r", "read:2"), (a, "other", "read:1")]:
            self.assertFalse(self.s.consume(key, *args))
        self.assertTrue(self.s.consume(key, a, "r", "read:1"))
        self.assertFalse(self.s.consume(key, a, "r", "read:1"))

    def test_expired(self):
        self.assertFalse(self.s.consume(self.s.ask(a, "r", "x", -1), a, "r", "x"))

    def test_guard(self):
        self.assertEqual(review("deny", 0), "deny")
        for rule, p in [
            ("ask", 0),
            ("allow", None),
            ("allow", float("nan")),
            ("unknown", 0),
        ]:
            self.assertEqual(review(rule, p), "ask")

    def test_stale(self):
        self.assertTrue(self.s.commit(a, 0, "first"))
        self.assertFalse(self.s.commit(a, 0, "late"))
        self.assertTrue(self.s.commit(b, 0, "independent"))
