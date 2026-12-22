"""Large-workspace, member isolation and retrieval regressions."""
import unittest
import random

import server
import test_server
from user_context import top_matches


class Summary(unittest.TestCase):
    setUp = test_server.API.setUp
    tearDown = test_server.API.tearDown
    post = test_server.API.post
    get = test_server.API.get

    def doc(self, kind, name="标题", user=1):
        return self.post("doc", dict(kind=kind, name=name, body="正文" * 2000 + "末尾"), user)["id"]

    def test_summary_and_legacy(self):
        for kind in ["技能", "智能体", "知识库", "代码草稿", "记忆库", "SOP", "评测集"]:
            self.doc(kind)
        self.doc("技能", "其他成员", 0)
        self.post("jobs", dict(sid=self.sid, text="查" * 90, nightly=True, kind="检索"), 1)
        full = self.get("state", 1)
        self.assertEqual(len(full["docs"]), 7)
        self.assertTrue(all(d["body"].endswith("末尾") for d in full["docs"]))
        self.assertIn("body", full["timers"][0])
        self.assertEqual(full, self.get("state?summary=false&choices=none&timers=false", 1))
        for choice, kinds in [("all", ["技能", "智能体"]), ("none", []),
                              ("agents", ["智能体"]), ("skills", ["技能"])]:
            result = self.get("state?summary=true&choices=" + choice, 1)
            self.assertEqual([d["kind"] for d in result["docs"]], kinds)
            self.assertTrue(all(set(d) == {"id","kind","name"} for d in result["docs"]))
            self.assertNotIn("末尾", str(result))
            self.assertNotIn("body", result["timers"][0])
            self.assertEqual(result["timers"][0]["preview"], "查" * 60)
        self.assertEqual(self.get("state?summary=true&timers=false", 1)["timers"], [])

    def test_recent_scope_and_totals(self):
        mine = self.post("jobs", dict(sid=self.sid, kind="检索", text="本人"), 1)
        for user in (0, 2):
            sid = self.post("session", {}, user)["id"]
            self.post("jobs", dict(sid=sid, kind="检索", text="其他"), user)
        for endpoint in ["state", "state?summary=true"]:
            member = self.get(endpoint, 1)
            self.assertEqual([row["id"] for row in member["jobs"]], [mine["id"]])
            self.assertEqual(member["totals"]["n"], 1)
            self.assertEqual(self.get(endpoint, 0)["totals"]["n"], 2)
            self.assertEqual(self.get(endpoint, 2)["totals"]["n"], 1)

    def test_pages_and_full_reads(self):
        ids = [self.doc("知识库", str(i)) for i in range(62)]
        other = self.doc("知识库", user=0)
        path = "docs?kind=知识库&before="
        page = self.get(path, 1)
        self.assertEqual(len(page["items"]), 30)
        self.assertEqual(page["items"][0]["preview"], "正文" * 50)
        self.assertNotIn("body", page["items"][0])
        self.doc("知识库", "翻页中新建")
        seen = []
        while True:
            seen.extend(row["id"] for row in page["items"])
            if not page["before"]:
                break
            page = self.get(path + page["before"], 1)
        self.assertEqual(seen, ids[::-1])
        self.assertTrue(self.get("docs/" + ids[0], 1)["body"].endswith("末尾"))
        for user in (0, 2):
            self.get("docs/" + ids[0], user, 403)
            self.get(path + ids[0], user, 403)
        for key in [other, self.doc("技能")]:
            self.get(path + key, 1, 403)
        self.post("docs", {"id":ids[0]}, 1)
        self.get("docs/" + ids[0], 1, 403)

    def test_summary_size_is_independent_of_knowledge(self):
        with server.db(True) as c:
            c.executemany("insert into docs values(?,?,?,?,?,?)",
                          ((server.uid(), "a", "b", "知识库", str(i), "文档" * 2000)
                           for i in range(500)))
        def size(path):
            response = self.client.get("/api/" + path, headers=self.headers[1])
            self.assertEqual(response.status_code, 200)
            return len(response.content)
        self.assertGreater(size("state"), 6000000)
        self.assertLess(size("state?summary=true"), 4096)
        self.assertLess(size("docs?kind=知识库"), 16000)


class Retrieval(unittest.TestCase):
    def test_early_stop_and_partial_matches(self):
        rows = [dict(name=str(i), body="报告") for i in range(500)]
        it = iter(rows)
        self.assertEqual(top_matches("报告", it, []), rows[:5])
        self.assertIs(next(it), rows[5])
        memory = [dict(name="尾部", body="报告成本")]
        self.assertEqual(top_matches("报告成本", rows, memory), memory + rows[:4])
        rng = random.Random(3)
        for _ in range(50):
            docs = [dict(name=str(i), body="".join(rng.choices("报告成本", k=5))) for i in range(40)]
            expected = sorted(docs, key=lambda d: -len(set(d["body"])))
            self.assertEqual(top_matches("报告成本", iter(docs), []), expected[:5])
