"""API regressions for submission identity, worker leases, cancellation and retry."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import unittest
from unittest.mock import patch

import server
import test_console
import test_server


class UserQueue(unittest.TestCase):
    setUp = test_server.API.setUp
    tearDown = test_server.API.tearDown
    get = test_server.API.get
    post = test_server.API.post

    def send(self, key, status=200, *, path="jobs", user=1, payload=None, **changes):
        body = dict(sid=self.sid, kind="检索", text="报告") if payload is None else payload
        response = self.client.post(
            "/api/" + path, json=dict(body, **changes),
            headers={**self.headers[user], "Idempotency-Key": key},
        )
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_concurrent_replays_and_independent_clicks(self):
        barrier = Barrier(12)

        def send(_):
            barrier.wait(timeout=10)
            return self.send("parallel", kind="模型")

        with ThreadPoolExecutor(max_workers=12) as pool:
            replies = list(pool.map(send, range(12)))
        ids = {item["id"] for item in replies}
        self.assertEqual(len(ids), 1)
        self.assertEqual(sum(bool(item.get("replayed")) for item in replies), 11)
        self.assertEqual(len(self.get("state", 1)["jobs"]), 1)
        with patch("server.generate", return_value=("ok", 7)) as model:
            self.assertTrue(server.work())
            self.assertFalse(server.work())
            server.init()
            self.assertIn(self.send("parallel", kind="模型")["id"], ids)
            self.assertNotIn(self.send("independent", kind="模型")["id"], ids)
            self.assertTrue(server.work())
            self.assertEqual(model.call_count, 2)
        body = dict(sid=self.sid, kind="检索", text="报告")
        self.assertNotEqual(self.post("jobs", body, 1)["id"], self.post("jobs", body, 1)["id"])

    def test_read_only_receipt_recovery(self):
        def lookup(key, user=1, status=200):
            return self.post("submissions/lookup", {"key":key}, user, status)

        lookup("bad key", status=422)
        missing = {"state":"unconfirmed"}
        self.assertEqual(lookup("lost"), missing)
        item = self.send("lost", kind="模型")
        for user in (0, 2):
            self.assertEqual(lookup("lost", user), missing)
        self.assertEqual(lookup("lost"), dict(**item, state="job", status="queued"))
        with patch("server.generate", return_value=("报告", 5)) as model:
            self.assertTrue(server.work())
            server.init()
            for _ in range(3):
                self.assertEqual(lookup("lost"), dict(**item, state="job", status="done"))
            self.assertFalse(server.work())
            self.assertEqual(model.call_count, 1)
        timer = self.send("timer", nightly=True)
        self.assertEqual(lookup("timer"), dict(**timer, state="timer"))
        self.post("timers", timer, 1)
        self.assertEqual(lookup("timer"), dict(**timer, state="removed"))
        self.assertFalse(self.get("state", 1)["timers"])

    def test_full_queue_allows_replay_and_releases_cancelled_slot(self):
        items = [self.send(str(n)) for n in range(30)]
        self.assertEqual(self.send("0")["id"], items[0]["id"])
        self.assertIn("队列已满", self.send("overflow", 429)["detail"])
        self.assertEqual(self.post("submissions/lookup", {"key":"overflow"}, 1),
                         {"state":"unconfirmed"})
        self.post("cancel", items[0], 1)
        replacement = self.send("overflow")
        self.assertNotEqual(items[0]["id"], replacement["id"])
        self.assertEqual(self.send("overflow")["id"], replacement["id"])
        self.assertEqual(sum(j["status"] == "queued" for j in self.get("state", 1)["jobs"]), 30)

    def test_scope_conflict_and_rollback(self):
        first = self.send("k")
        self.send("k", 409, text="不同输入")
        self.send("bad key", 422)
        self.send("no-commit", 403, sid="no-session")
        self.assertIn("id", self.send("no-commit"))
        for user in (0, 2):
            sid = self.post("session", {}, user)["id"]
            self.assertNotEqual(first["id"], self.send("k", user=user, sid=sid)["id"])
            self.post("cancel", {"id":first["id"]}, user, 403)
            self.get("jobs?sid=" + self.sid, user, 403)
        self.assertEqual(self.get("job/" + first["id"], 1)["status"], "queued")

    def test_cancel_before_and_after_claim(self):
        first = self.send("original")
        for _ in range(2):
            self.assertEqual(self.post("cancel", first, 1), dict(**first, status="cancelled"))
        self.assertFalse(server.work())
        self.assertEqual(self.send("original")["id"], first["id"])
        self.assertFalse(server.work())
        retry = "job/" + first["id"] + "/retry"
        self.send("retry", 403, user=0, path=retry, payload={})
        second = self.send("retry", path=retry, payload={})
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual(self.send("retry", path=retry, payload={})["id"], second["id"])
        self.assertEqual(self.get("job/" + first["id"], 1)["status"], "cancelled")
        row = server.tick()
        self.assertEqual(row["id"], second["id"])
        self.assertIn("运行", self.post("cancel", second, 1, 409)["detail"])
        self.assertEqual(self.get("job/" + second["id"], 1)["status"], "running")
        self.send("bad", 409, path="job/" + second["id"] + "/retry", payload={})
        server.execute(row)
        self.assertIn("完成", self.post("cancel", second, 1, 409)["detail"])
        self.assertFalse(self.get("job/" + second["id"], 1)["retryable"])
        self.assertFalse(server.work())

    def test_retry_after_failure_does_not_rewrite_history(self):
        first = self.send("failed", kind="模型", context_mode="single")
        with patch("server.generate", side_effect=TimeoutError("private upstream message")):
            self.assertTrue(server.work())
        failed = self.get("job/" + first["id"], 1)
        self.assertTrue(failed["retryable"])
        self.assertIn("远端可能已执行", failed["output"])
        self.assertNotIn("private upstream message", failed["output"])
        self.assertIsNone(failed["used"])
        second = self.send("retry", path="job/" + first["id"] + "/retry", payload={})
        with patch("server.generate", return_value=("结果", 10)) as model:
            self.assertTrue(server.work())
            self.assertEqual(model.call_args.args[-1], "报告")
        done = self.get("job/" + second["id"], 1)
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["body"], failed["body"])
        self.assertEqual(self.get("job/" + failed["id"], 1)["status"], "error")

    def test_unknown_or_external_work_is_not_retried(self):
        external = self.send("tool", kind="代码")
        self.post("cancel", external, 1)
        self.send("retry-tool", 409, path="job/" + external["id"] + "/retry", payload={})
        original = self.send("late", kind="模型")
        self.assertEqual(server.tick()["id"], original["id"])
        with server.db(True) as c:
            c.execute("update jobs set updated=0 where id=?", (original["id"],))
        self.assertIsNone(server.tick())
        self.assertEqual(self.get("job/" + original["id"], 1)["status"], "unknown")
        self.send("retry-late", 409, path="job/" + original["id"] + "/retry", payload={})

    def test_timer_and_replay_after_delete(self):
        timer = self.send("night", nightly=True)
        self.assertEqual(self.send("night", nightly=True)["id"], timer["id"])
        self.assertEqual(len(self.get("state", 1)["timers"]), 1)
        self.post("timers", timer, 1)
        self.send("night", 409, nightly=True)
        self.assertFalse(self.get("state", 1)["timers"])

    def test_conditional_detail(self):
        item = self.send("watch", text="任务内容" * 3000)
        path = "job/" + item["id"]
        watch = path + "?if_status=queued"
        self.get(watch, 2, 403)
        self.assertEqual(self.get(watch, 1), dict(**item, status="queued", unchanged=True))
        row = server.tick()
        self.assertIn("body", self.get(watch, 1))
        self.assertTrue(self.get(path + "?if_status=running", 1)["unchanged"])
        server.execute(row)
        self.assertIn("output", self.get(path + "?if_status=running", 1))
        self.assertIn("output", self.get(path + "?if_status=done", 1))

    def test_concurrent_cancel_and_claim(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            for index in range(10):
                item = self.send("race-" + str(index))
                start = Barrier(2)
                def cancel():
                    start.wait(timeout=10)
                    return self.client.post("/api/cancel", json=item, headers=self.headers[1])
                def claim():
                    start.wait(timeout=10)
                    return server.tick()
                post, lease = pool.submit(cancel), pool.submit(claim)
                response, row = post.result(), lease.result()
                if row is None:
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(self.get("job/" + item["id"], 1)["status"], "cancelled")
                else:
                    self.assertEqual(response.status_code, 409)
                    self.assertEqual(row["id"], item["id"])
                    server.execute(row)
                    self.assertEqual(self.get("job/" + item["id"], 1)["status"], "done")
                self.assertFalse(server.work())

    def test_old_results_and_cursor_ties(self):
        first = self.send("first")
        server.work()
        other = self.post("session", {}, 1)["id"]
        outsider = self.send("other", sid=other)
        with server.db(True) as c:
            c.executemany(
                """insert into jobs select ?,t,u,sid,body,status,created,updated,output,
                   used,saved,model from jobs where id=?""",
                [(server.uid(), first["id"]) for _ in range(105)],
            )
        path = "jobs?sid=" + self.sid
        self.get(path + "&before=" + outsider["id"], 1, 403)
        cursor, ids = "", []
        for _ in range(4):
            page = self.get(path + "&before=" + cursor, 1)
            ids.extend(item["id"] for item in page["items"])
            cursor = page["before"]
        self.assertFalse(cursor)
        self.assertEqual(len(set(ids)), 106)
        self.assertEqual(ids, sorted(ids, reverse=True))
        self.assertIn(first["id"], ids)
        self.assertNotIn(outsider["id"], ids)


class LaunchReceipts(unittest.TestCase):
    setUp = test_console.Console.setUp
    post = test_console.Console.post
    save = test_console.Console.save

    def test_runtime_and_form(self):
        template = self.save("Harness 配置", dict(指令="报告", 任务="chat", 引擎="检索"))
        deployment = self.save("智能体运行时", dict(配置=template["id"], 并发上限=1))
        for i, path in enumerate(("console/launch", "runtime/" + deployment["id"] + "/invoke")):
            body = dict(id=deployment["id"], sid=self.sid, text="输入")
            headers = {**self.users[0], "Idempotency-Key":"launch-" + str(i)}
            responses = [self.client.post("/api/" + path, headers=headers, json=body)
                         for _ in range(2)]
            self.assertEqual([r.status_code for r in responses], [200, 200])
            self.assertEqual(responses[0].json()["id"], responses[1].json()["id"])
            self.assertTrue(server.work())
            self.assertFalse(server.work())
