"""Exercise the real job queue, administration API, cache and outbound request builder."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import os
from threading import Barrier
import unittest
from unittest.mock import patch

import server
import test_token_governance as suite
import token_governance as tg
import token_economy as economy


def reply(reason="stop", total=36):
    return {"choices":[{"finish_reason":reason,"message":{"content":"checked"}}],
            "usage":{"total_tokens":total}}


class Economy(unittest.TestCase):
    setUp = suite.Governance.setUp
    tearDown = suite.Governance.tearDown
    get = suite.Governance.get
    post = suite.Governance.post
    execute = suite.Governance.execute
    save = suite.Governance.save
    overview = suite.Governance.overview

    def fresh(self, user=1, text="test", cache=True, **kw):
        sid = self.post("session",{},user)["id"]
        return self.post("jobs",dict(sid=sid,kind="模型",text=text,cache=cache,**kw),user)["id"]

    def run_fresh(self, user=1, **kw):
        k = self.fresh(user, **kw)
        self.assertTrue(server.work())
        job = self.get("job/"+k, user)
        self.assertEqual(job["status"],"done",job["output"])
        return job

    def stats(self):
        return self.get("governance/economy")["stats"]

    def test_policy_and_access(self):
        self.get("governance/economy",1,403)
        self.get("governance/economy?days=32",0,422)
        p = self.get("governance/economy")["policy"]
        self.assertFalse(p["personal_cache"])
        self.assertEqual(p["simple_output"],0)
        for fields in (dict(simple_output=-1),dict(cache_seconds=3601),dict(personal_cache=1)):
            self.post("governance/policy",dict(p,**fields),0,422)
        self.save(optimize=True, simple_output=128, output=512)
        req=dict(agent="模型",user="b",task="trial",model="Qwen-Fast-local",input_budget=50)
        self.assertEqual(self.post("governance/evaluate",req)["output_budget"],512)
        self.assertEqual(self.post("governance/evaluate",dict(req,simple_chat=True))["output_budget"],128)
        self.assertEqual(self.overview()["total"]["calls"],0)
        self.post("governance/policy",p,0,409)

    def test_output_sent_and_reserved(self):
        self.save(optimize=True,simple_output=150,output=900)
        observed=[]
        def send(cfg,path,body):
            size=tg.estimate(body["messages"][0]["content"])
            with server.db() as c:
                amt=c.execute("SELECT reserved FROM tg_calls WHERE state='pending'").fetchone()[0]
            observed.append((body["max_tokens"],amt-size))
            return reply()
        with patch("adapters.request",side_effect=send):
            self.run_fresh()
            self.run_fresh(complex=True)
            self.run_fresh(task="code")
            self.run_fresh(text="文"*690)
            self.post("doc",dict(kind="技能",name="custom",body="保留术语"),1)
            self.run_fresh(skill="custom")
            self.run_fresh(remember=True)
            self.execute("SOP","step")
        self.assertEqual(observed,[(150,150)]+[(900,900)]*6)
        self.assertEqual(self.stats()["short_cap"],1)
        self.assertEqual(self.stats()["tokens"],7*36)

    def test_default_cache_opt_in_revision_and_expiry(self):
        with patch("adapters.request",return_value=reply()) as send:
            self.run_fresh()
            self.run_fresh()
            self.assertEqual(send.call_count,2)
            self.save(personal_cache=True,cache_seconds=120)
            self.run_fresh()
            self.assertEqual(self.run_fresh()["saved"],36)
            self.run_fresh(cache=False)
            self.assertEqual(send.call_count,4)
            with server.db(True) as c:
                c.execute("UPDATE cache SET expires=0")
            self.run_fresh()
            self.save(personal_cache=True,cache_seconds=60)
            self.run_fresh()
            self.save(cache_seconds=0)
            self.execute("SOP",cache=True)
            self.execute("SOP",cache=True)
            self.assertEqual(send.call_count,8)
        stats=self.stats()
        self.assertEqual((stats["hits"],stats["personal_hit"],stats["avoided"]),(1,1,36))
        self.assertEqual(stats["tokens"],8*36)

    def test_no_cross_user_tenant_or_context_reuse(self):
        self.save(personal_cache=True)
        Path(os.environ["CONFIG"]).write_text(json.dumps({"a":self.cfg,"other":self.cfg}))
        self.post("governance/policy",dict(personal_cache=True),2)
        with patch("adapters.request",return_value=reply()) as send:
            self.run_fresh(0)
            self.run_fresh(1)
            self.run_fresh(2)
            self.run_fresh(2)
            self.post("doc",dict(kind="知识库",name="kb",body="test manual"),1)
            self.run_fresh(1)
            self.run_fresh(1)
            self.assertEqual(send.call_count,4)
        self.assertEqual(self.stats()["measured"],3)
        self.assertEqual(self.stats()["hits"],1)
        self.assertEqual(self.get("governance/economy",2)["stats"]["measured"],1)
        self.assertNotIn("test manual",str(self.stats()))

    def test_parallel_identical_jobs_only_send_once(self):
        self.save(personal_cache=True)
        keys=[self.fresh() for _ in range(4)]
        # Tenant defaults to three running jobs. Force the first three to contend
        # on the same key, then let the queue drain its fourth job normally.
        barrier = Barrier(3)
        serialize = economy.serialize
        def together(key):
            barrier.wait(timeout=8)
            return serialize(key)
        with patch("adapters.request",return_value=reply()) as request, ThreadPoolExecutor(3) as pool:
            with patch("token_economy.serialize",side_effect=together):
                futures=[pool.submit(server.work) for _ in range(3)]
                self.assertTrue(all(f.result(timeout=12) for f in futures))
            self.assertTrue(server.work())
            self.assertEqual(request.call_count,1)
        self.assertEqual(self.stats()["hits"],3)
        self.assertEqual(sum(self.get("job/"+k,1)["used"] for k in keys),36)
        self.assertEqual(economy._active,{})

    def test_truncation_failure_and_missing_never_seed_personal_cache(self):
        self.save(personal_cache=True,optimize=True,simple_output=20)
        with patch("adapters.request",side_effect=[RuntimeError(),reply("length"),
                reply(total=None),reply(),reply()]) as send:
            self.assertEqual(self.execute("模型","test",cache=True)["status"],"error")
            for _ in range(4):
                self.run_fresh()
            self.assertEqual(send.call_count,4)
        stats=self.stats()
        self.assertEqual((stats["failures"],stats["missing"],stats["truncated"],stats["hits"]),(1,1,1,1))
        self.assertEqual(stats["tokens"],72)
        self.assertEqual(stats["avoided"],36)
        self.assertEqual(economy._active,{})

    def test_degraded_reply_not_cached(self):
        self.save(personal_cache=True,action="degrade",task=180)
        with patch("adapters.request",return_value=reply()) as send:
            for _ in range(2):
                self.run_fresh()
        self.assertEqual(send.call_count,2)
        self.assertTrue(all(r["decision"]=="degrade" for r in self.get("governance/events")))

    def test_long_document_focus_and_utf8_budget(self):
        p=tg.Policy(optimize=True,focus_excerpt=True,retrieval=130)
        text="背景材料。"*450+"阀门型号 ZQ-542 额定压力 10MPa。"+"附录"*100
        metrics={}
        prompt=tg.optimize_prompt(p,"ZQ-542","", "",[],[],[dict(name="手册",body=text)],False,metrics)
        self.assertIn("10MPa",prompt)
        self.assertTrue(prompt.endswith("ZQ-542"))
        self.assertEqual(metrics["shifted"],1)
        self.assertLessEqual(metrics["reference_bytes"],130)
        for n in range(0,250):
            excerpt,_=economy.excerpt(text,"ZQ-542",n)
            self.assertLessEqual(len(excerpt.encode()),n)
            self.assertNotIn("�",excerpt)
        self.assertEqual(economy.excerpt(text,"absent",15),("背景材料。",False))

    def test_account_for_context_growth(self):
        self.save(optimize=True)
        with patch("adapters.request",return_value=reply()) as send:
            self.run_fresh()
            self.post("doc",dict(kind="技能",name="long",body="x"*7200),1)
            self.run_fresh(skill="long")
            self.assertIn("x"*7200, send.call_args.args[2]["messages"][0]["content"])
            # Bounded JSON preserves the full skill. Expanded history labels
            # can still cost more bytes than the compact conversation format.
            for turn in range(5):
                self.execute("模型", "turn "+str(turn))
        self.assertGreater(self.stats()["growth"],0)
        self.assertGreater(self.stats()["trimmed"],0)
        self.assertEqual(self.stats()["avoided"],0)

    def test_zero_retrieval_avoids_bm25_but_keeps_explicit_search(self):
        self.save(optimize=True,top_k=0)
        self.post("doc",dict(kind="知识库",name="test",body="manual"),1)
        with patch("server.recall",return_value=[]) as recall, patch("adapters.request",return_value=reply()) as send:
            self.run_fresh(cache=False)
            self.assertNotIn("manual",send.call_args.args[2]["messages"][0]["content"])
            self.save(top_k=5,retrieval=0)
            self.run_fresh(cache=False)
            self.assertEqual(recall.call_count,0)
            self.assertEqual(self.stats()["retrieval_skipped"],2)
            self.assertEqual(self.get("governance/analysis")["tools"],[])
            self.assertIn("manual",self.execute("检索","test")["output"])
            self.assertEqual(recall.call_count,1)

    def test_unconfirmed_finish_cannot_seed_personal_cache(self):
        self.save(personal_cache=True)
        unknown = reply()
        del unknown["choices"][0]["finish_reason"]
        with patch("adapters.request", side_effect=[unknown, reply("content_filter"), reply(), reply()]) as send:
            for _ in range(4):
                self.run_fresh()
        self.assertEqual((send.call_count, self.stats()["hits"]), (3, 1))

    def test_usage_shapes_settle_without_false_hits(self):
        self.save(personal_cache=True, optimize=True, simple_output=30)
        malformed = ["unavailable", [1], None, {"total_tokens": True},
                     {"total_tokens": -1}, {"completion_tokens": 2},
                     {"prompt_tokens": 12, "completion_tokens": 7, "total_tokens": 1},
                     {"prompt_tokens": 12, "completion_tokens": 7, "total_tokens": "19"}]
        responses = [dict(reply(), usage=value) for value in malformed]
        responses.append(dict(reply(), usage={"prompt_tokens": 12, "completion_tokens": 7}))
        with patch("adapters.request", side_effect=responses) as send:
            for value in malformed:
                with self.subTest(usage=value):
                    self.assertIsNone(self.run_fresh()["used"])
            self.assertEqual(self.run_fresh()["used"], 19)
            self.assertEqual(self.run_fresh()["saved"], 19)
        self.assertEqual(send.call_count, len(responses))
        stats = self.stats()
        self.assertEqual((stats["missing"], stats["tokens"], stats["hits"]), (len(malformed), 19, 1))
        self.assertEqual(self.overview()["today"]["estimated"], len(malformed)*(tg.estimate("test")+30))

    def test_failed_response_preserves_usage_on_job_and_ledger(self):
        self.save(personal_cache=True)
        for payload in (dict(reply(), choices=[]), dict(reply(), choices=[
                {"finish_reason": "stop", "message": {"content": None}}])):
            with patch("adapters.request", return_value=payload):
                job = self.execute("模型", "test", cache=True)
                self.assertEqual((job["status"], job["used"]), ("error", 36))
        self.assertEqual((self.stats()["tokens"], self.stats()["failures"]), (72, 2))
        self.assertEqual(self.overview()["today"]["pending"], 0)
        with server.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM cache").fetchone()[0], 0)

    def test_disable_cache_during_inference(self):
        self.save(personal_cache=True)
        def change(*args):
            self.save(cache_seconds=0)
            return reply()
        with patch("adapters.request", side_effect=change):
            self.run_fresh()
        with server.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM cache").fetchone()[0], 0)

    def test_budget_exact_hit_one_short_and_missing_hold(self):
        size = tg.estimate("test")
        self.save(action="block", optimize=True, personal_cache=True, simple_output=10,
                  daily=size+10)
        with patch("adapters.request", return_value=reply(total=size+10)) as send:
            self.assertEqual(self.run_fresh()["used"], size+10)
            self.assertEqual(self.run_fresh()["saved"], size+10)
            self.assertIn("全租户超额", self.execute("模型", "test", cache=False)["output"])
            self.save(daily=2*(size+10)-1)
            self.assertIn("全租户超额", self.execute("模型", "test", cache=True)["output"])
            self.save(action="degrade")
            send.return_value = reply(total=None)
            self.assertIsNone(self.run_fresh()["used"])
            self.assertEqual(send.call_args.args[2]["max_tokens"], 9)
            self.assertEqual(self.overview()["today"]["estimated"], size+9)
            self.assertIn("全租户超额", self.execute("模型", "test", cache=True)["output"])
            self.assertEqual(send.call_count, 2)

    def test_parallel_failure_retries_once_then_hits(self):
        self.save(personal_cache=True)
        keys = [self.fresh() for _ in range(3)]
        barrier = Barrier(3)
        serialize = economy.serialize
        def together(key):
            barrier.wait(timeout=8)
            return serialize(key)
        with patch("adapters.request", side_effect=[TimeoutError(), reply()]) as send, \
                patch("token_economy.serialize", side_effect=together), ThreadPoolExecutor(3) as pool:
            futures = [pool.submit(server.work) for _ in keys]
            self.assertTrue(all(f.result(timeout=15) for f in futures))
            self.assertEqual(send.call_count, 2)
        jobs = [self.get("job/"+k, 1) for k in keys]
        self.assertCountEqual([j["status"] for j in jobs], ["done", "done", "error"])
        self.assertEqual((self.stats()["failures"], self.stats()["hits"]), (1, 1))
        self.assertEqual(economy._active, {})

    def test_distinct_principals_run_concurrently(self):
        Path(os.environ["CONFIG"]).write_text(json.dumps({"a": self.cfg, "other": self.cfg}))
        self.save(personal_cache=True)
        self.post("governance/policy", dict(personal_cache=True), 2)
        users = [0, 1, 2]
        jobs = [self.fresh(u) for u in users]
        barrier = Barrier(3)
        def send(*args):
            data = reply()
            data["choices"][0]["message"]["content"] = str(barrier.wait(timeout=8))
            return data
        with patch("adapters.request", side_effect=send) as gateway, ThreadPoolExecutor(3) as pool:
            futures = [pool.submit(server.work) for _ in jobs]
            self.assertTrue(all(f.result(timeout=15) for f in futures))
            outputs = [self.get("job/"+k, u)["output"] for k,u in zip(jobs, users)]
            self.assertCountEqual(outputs, ["0\n","1\n","2\n"])
            self.assertEqual([self.run_fresh(u)["output"] for u in users], outputs)
            self.assertEqual(gateway.call_count, 3)
        self.assertEqual(self.stats()["hits"], 2)
        self.assertEqual(self.get("governance/economy", 2)["stats"]["hits"], 1)

    def test_expiry_is_exclusive_and_pause_overrides_warm_entry(self):
        self.save(personal_cache=True)
        meter = tg.Meter(server.db, "a", "b", "模型", "warm")
        with server.db(True) as c:
            c.execute("INSERT INTO cache VALUES('a','b','','key','answer',12,100)")
        with patch("token_governance.time.time", return_value=100):
            self.assertIsNone(meter.lookup("model", "", "key", True))
        with patch("token_governance.time.time", return_value=99):
            self.assertEqual(meter.lookup("model", "", "key", True)[0], "answer")
        self.save(paused=["b"])
        with patch("token_governance.time.time", return_value=99):
            with self.assertRaisesRegex(tg.Blocked, "暂停"):
                meter.lookup("model", "", "key", True)

    def test_simple_limit_is_inclusive_in_utf8_bytes(self):
        self.save(personal_cache=True, optimize=True, output=120, simple_output=20)
        exact = "文"*682 + "ab"
        with patch("adapters.request", return_value=reply()) as send:
            for query in [exact, exact, exact+"c", exact+"c"]:
                self.run_fresh(text=query)
        self.assertEqual([c.args[2]["max_tokens"] for c in send.call_args_list], [20, 120, 120])
        self.assertEqual(self.stats()["personal_hit"], 1)

    def test_sop_failure_after_success_charges_both_steps(self):
        with patch("adapters.request", side_effect=[reply(total=14), dict(reply(total=7), choices=[])]):
            job = self.execute("SOP", "first\nsecond", cache=True)
        self.assertEqual((job["status"], job["used"]), ("error", 21))
        self.assertEqual(self.stats()["tokens"], 21)
        self.assertEqual(self.overview()["today"]["pending"], 0)

    def test_pending_blocks_distinct_key_without_serializing_gateway(self):
        from threading import Event
        entered, finish = Event(), Event()
        self.save(action="block", optimize=True, personal_cache=True,
                  daily=tg.estimate("first")+20, simple_output=20)
        first = self.fresh(text="first")
        other = self.fresh(text="other")
        def slow(*args):
            entered.set()
            self.assertTrue(finish.wait(10))
            return reply()
        with patch("adapters.request", side_effect=slow) as send, ThreadPoolExecutor(2) as pool:
            worker = pool.submit(server.work)
            try:
                self.assertTrue(entered.wait(5))
                self.assertTrue(pool.submit(server.work).result(timeout=5))
                self.assertIn("全租户超额", self.get("job/"+other, 1)["output"])
            finally:
                finish.set()
            self.assertTrue(worker.result(timeout=10))
            self.assertEqual(send.call_count, 1)
        self.assertEqual(self.get("job/"+first, 1)["used"], 36)
        self.assertEqual(self.overview()["today"]["pending"], 0)
        self.assertEqual(economy._active, {})
