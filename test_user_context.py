"""Exercise the same authenticated API and worker as the user console."""
import json
import unittest
from unittest.mock import patch

import server
import test_server
from user_context import bounded_context, top_matches


class Ranking(unittest.TestCase):
    def test_stable_ranking(self):
        docs = [dict(name=str(i), body="报告") for i in range(10)]
        memory = [dict(name="归档", body="报告 QA", score=2.4)]
        self.assertEqual(top_matches("QA 报告", iter(docs), memory), memory + docs[:4])
        self.assertEqual(top_matches("???", iter(docs), memory), [])

    def test_well_formed_and_deduplicated(self):
        doc = dict(name="abc", body="周报")
        long = dict(name="long", body='"文\n' * 5000)
        value = bounded_context("保留指定技能", [dict(doc, score=1.0)], [doc, long])
        self.assertLessEqual(len(value), 6500)
        self.assertEqual(value.count("周报"), 1)
        obj = json.loads(value)
        self.assertEqual(obj["skill"], "保留指定技能")
        self.assertTrue(obj["knowledge"][-1]["body"].endswith("…"))


    def test_memory_survives_long_document(self):
        data = bounded_context("技能", [dict(name="m", body="记忆")],
                               [dict(name="长文", body="长" * 9000)])
        self.assertLessEqual(len(data), 6500)
        self.assertEqual(json.loads(data)["memory"][0]["body"], "记忆")


class UserJobs(unittest.TestCase):
    setUp = test_server.API.setUp
    tearDown = test_server.API.tearDown
    post = test_server.API.post
    get = test_server.API.get
    execute = test_server.API.execute

    def test_single_cache_and_history(self):
        self.post("doc", dict(kind="技能", name="文风", body="简洁"), 1)
        self.post("doc", dict(kind="知识库", name="问", body="项目知识"), 1)
        args = dict(context_mode="single", cache=True, skill="文风")
        with patch("server.generate", return_value=("独立结果", 19)) as model:
            self.execute("模型", "上轮")
            with patch("server.recall", side_effect=AssertionError):
                first = self.execute("模型", "问", **args)
                again = self.execute("模型", "问", **args)
            self.assertEqual(first["status"], "done")
            self.assertEqual(model.call_count, 2)
            self.assertEqual(model.call_args.args[-1], "简洁\n问")
            self.assertEqual(first["usage"], dict(attempts=1, hits=0, input_bytes=10))
            self.assertEqual(again["usage"], dict(attempts=0, hits=1, input_bytes=0))
            self.assertEqual((again["used"], again["saved"]), (0, 19))
            self.get("job/" + again["id"], 2, 403)
            self.execute("模型", "问后续")
            context, history, text = model.call_args.args[-1].split("\n")
            self.assertIn("项目知识", context)
            self.assertEqual(json.loads(history), [["上轮", "独立结果\n"]])
            self.assertEqual(text, "问后续")
            self.sid = self.post("session", {}, 1)["id"]
            self.assertEqual(self.execute("模型", "问", **args)["usage"]["hits"], 0)

    def test_policy_and_expiry(self):
        opts = dict(cache=True, context_mode="single")
        with patch("server.generate", return_value=("ok", 5)) as model:
            self.execute("模型", **opts)
            with server.db(True) as c:
                c.execute("update cache set expires=0")
            self.execute("模型", **opts)
            self.assertEqual(model.call_count, 2)
            self.post("routing", dict(enabled=[], rev=0))
            self.assertEqual(self.execute("模型", **opts)["status"], "error")
            self.assertEqual(model.call_count, 2)

    def test_non_metered_and_failed(self):
        opts = dict(cache=True, context_mode="single")
        with patch("server.generate", return_value=("ok", None)) as model:
            self.execute("模型", **opts)
            result = self.execute("模型", **opts)
            self.assertIsNone(result["used"])
            self.assertEqual(result["saved"], 0)
            self.assertEqual(model.call_count, 2)
        with patch("server.generate", side_effect=TimeoutError):
            failure = self.execute("模型", **opts)
            self.assertEqual(failure["status"], "error")
            self.assertEqual(failure["usage"]["attempts"], 1)
            self.assertIsNone(failure["used"])

    def test_scoped_modes(self):
        for options in [dict(kind="检索"), dict(kind="模型", remember=True)]:
            self.post("jobs", dict(sid=self.sid, context_mode="single", text="试", **options), 1, 422)
        with patch("server.recall", side_effect=AssertionError):
            self.assertEqual(self.execute("评测", "42", expected="42")["output"], "通过")
        with patch("server.generate", return_value=("step1", 5)) as model:
            r = self.execute("SOP", "一\n二", context_mode="single", cache=True)
            self.assertIn("step1", model.call_args.args[-1])
            self.assertEqual(r["usage"]["attempts"], 2)
            r = self.execute("SOP", "一\n二", context_mode="single", cache=True)
            self.assertEqual(r["usage"]["hits"], 2)

    def test_long_turn_is_parseable(self):
        with patch("server.generate", return_value=('"\n' * 10000, 5)) as model:
            self.execute("模型", "测试")
            self.execute("模型", "再试")
            prefix, history, current = model.call_args.args[-1].split("\n")
            self.assertLessEqual(len(history), 4000)
            self.assertEqual(json.loads(history)[0][0], "测试")
            self.assertEqual(current, "再试")

    def test_blank_steps_do_not_call_model(self):
        with patch("server.generate", return_value=("结果", 3)) as model:
            row = self.execute("SOP", "第一步\r\n \n\t\n  第二步\n", context_mode="single")
            self.assertEqual(row["status"], "done")
            self.assertEqual(row["usage"]["attempts"], 2)
            self.assertEqual(row["used"], 6)
            self.assertEqual([c.args[-1] for c in model.call_args_list],
                             ["第一步", "结果\n\n  第二步"])
        for nightly in (True, False):
            detail = self.post("jobs", dict(sid=self.sid, kind="SOP", text="步骤\n" * 11,
                                             nightly=nightly), 1, 422)
            self.assertIn("10", detail["detail"])
        self.assertFalse(self.get("state", 1)["timers"])
        self.assertFalse(server.work())

    def test_gateway_usage_optional(self):
        for usage in [None, {}, "unknown", {"total_tokens": True}, {"total_tokens": -1},
                      {"total_tokens": 2**64}]:
            response = {"choices": [{"message": {"content": "可用答复"}}], "usage": usage}
            with self.subTest(usage=usage), patch("adapters.request", return_value=response) as rpc:
                for _ in range(2):
                    row = self.execute("模型", "固定输入", context_mode="single", cache=True)
                    self.assertEqual(row["status"], "done")
                    self.assertEqual(row["output"].strip(), "可用答复")
                    self.assertIsNone(row["used"])
                    self.assertEqual(row["usage"]["hits"], 0)
                self.assertEqual(rpc.call_count, 2)

    def test_bad_reply_does_not_poison_cache(self):
        opts = dict(context_mode="single", cache=True)
        with patch("server.generate", side_effect=[(" ", 4), (None, 2), ("新答复", 7),
                                                    ("替换旧空值", 8)]) as model:
            for tokens in (4, 2):
                row = self.execute("模型", "相同输入", **opts)
                self.assertEqual(row["status"], "error")
                self.assertIn("未返回有效正文", row["output"])
                self.assertEqual(row["used"], tokens)
                with server.db() as c:
                    self.assertEqual(c.execute("select count(*) from cache").fetchone()[0], 0)
            self.assertEqual(self.execute("模型", "相同输入", **opts)["status"], "done")
            with server.db(True) as c:
                c.execute("update cache set answer='  '")
            self.assertIn("替换旧空值", self.execute("模型", "相同输入", **opts)["output"])
            self.assertEqual(self.execute("模型", "相同输入", **opts)["saved"], 8)
            self.assertEqual(model.call_count, 4)

    def test_expiry_boundary_with_controlled_clock(self):
        opts = dict(context_mode="single", cache=True)
        with patch("server.time", wraps=server.time) as clock, patch("token_governance.time", clock), patch(
            "server.generate", return_value=("模拟", 12)
        ) as model:
            for second, hits in [(0, 0), (3599, 1), (3600, 0), (3601, 1)]:
                clock.time.return_value = 1700000000 + second
                row = self.execute("模型", "测试边界", **opts)
                self.assertEqual(row["usage"]["hits"], hits)
            self.assertEqual(model.call_count, 2)
