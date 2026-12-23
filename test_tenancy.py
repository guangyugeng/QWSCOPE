"""Temporary databases and local requests only. No deploy-time credentials."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import server as s
import tenancy as mt


class Tenants(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        cfg = root / "config.json"
        cfg.write_text(
            json.dumps(
                {
                    t: {
                        "gateway": {
                            "url": "https://127.0.0.1/v1",
                            "models": {"Qwen-Fast-local": "local"},
                        },
                        "sandbox": {"domain": t + ".internal"},
                    }
                    for t in ("red", "blue")
                }
            )
        )
        for ctx in (
            patch.object(s, "DB", str(root / "hub.db")),
            patch.dict(os.environ, WORKERS="0", CONFIG=str(cfg)),
        ):
            self.enterContext(ctx)
        self.client = TestClient(s.app).__enter__()
        self.addCleanup(lambda: self.client.__exit__(None, None, None))
        with s.db(True) as c:
            self.root = mt.root_key(c, "root")
        self.red = self.create("red")
        self.blue = self.create("blue")
        self.user = self.api(self.red, "member", {"name": "lin"})["token"]

    def api(self, token, path, body=None, status=200):
        args = {"headers": {"Authorization": "Bearer " + token}}
        if body is not None:
            args["json"] = body
        r = self.client.request(
            "GET" if body is None else "POST", "/api/" + path, **args
        )
        self.assertEqual(status, r.status_code, (path, r.text[:500]))
        return r.json()

    def create(self, t):
        return self.api(self.root, "platform/create", dict(tenant=t, owner="owner"))[
            "token"
        ]

    def info(self, t):
        return next(
            r
            for r in self.api(self.root, "platform/overview")["tenants"]
            if r["t"] == t
        )

    def change(self, action, t="red", status=200, **kw):
        return self.api(
            self.root,
            "platform/change",
            dict(action=action, tenant=t, rev=self.info(t)["rev"], **kw),
            status,
        )

    def settings(self, t="red", **kw):
        self.change("edit", t, limits=dict(self.info(t)["limits"], **kw))

    def member(self, action, name="lin", status=200, **kw):
        return self.api(
            self.red, "org/change", dict(name=name, action=action, **kw), status
        )

    def session(self, who):
        return self.api(who, "session", {})["id"]

    def job(self, who, kind, status=200, **kw):
        return self.api(
            who,
            "jobs",
            dict(sid=self.session(who), kind=kind, text="hello", **kw),
            status,
        )

    def test_stores_and_three_levels(self):
        self.api(self.red, "platform/overview", status=401)
        self.api(self.root, "state", status=401)
        self.api(self.user, "org/state", status=403)
        self.api(self.user, "member", {"name": "other"}, 403)
        self.api(self.user, "governance/overview", status=403)
        self.api(
            self.root, "platform/create", dict(tenant="red", owner="duplicate"), 409
        )
        self.api(self.user, "doc", dict(kind="知识库", name="a", body="hello world"))
        self.assertEqual(self.api(self.blue, "state")["docs"], [])
        self.assertEqual(self.api(self.red, "state")["docs"], [])
        self.assertEqual(self.info("red")["bytes"], 11)
        self.assertNotIn("hello world", str(self.info("red")))
        with s.db() as c:
            self.assertEqual(c.execute("select count(*) from docs").fetchone()[0], 0)
            stores = [r[0] for r in c.execute("select store from mt_tenants")]
        self.assertEqual(len(set(stores)), 2)
        for store in stores:
            self.assertTrue((mt.folder(s.DB, store) / "tenant.db").is_file())
        jid = self.job(self.user, "检索")["id"]
        self.assertTrue(s.work())
        self.assertIn("hello world", self.api(self.user, "job/" + jid)["output"])
        self.api(self.blue, "job/" + jid, status=403)

    def test_pause_recovery_and_revisions(self):
        self.job(self.user, "检索")
        self.change("pause")
        self.api(self.red, "state", status=403)
        self.api(
            self.root,
            "platform/change",
            dict(tenant="red", rev=1, action="resume"),
            409,
        )
        self.assertFalse(s.work())
        self.assertEqual(self.info("red")["queued"], 0)
        self.change("delete", confirm="wrong", status=422)
        self.change("delete", confirm="red")
        self.change("restore")
        self.change("resume")
        self.api(self.red, "state", status=401)
        token = self.change("owner", owner="owner", confirm="red")["token"]
        self.assertEqual(self.api(token, "state")["t"], "red")

    def test_rbac_and_seats(self):
        self.settings(seats=2)
        self.api(self.red, "member", dict(name="z"), 409)
        self.member("department", "研发")
        self.member("department", "设计", parent="研发")
        self.member("department", "研发", parent="设计", status=409)
        self.member("role", "读者", grants=["knowledge"])
        self.member("assign", role="读者", dept="设计")
        self.member("remove_department", "设计", status=409)
        self.member("remove_role", "读者", status=409)
        self.job(self.user, "模型", 403)
        self.job(self.user, "代码", 403)
        self.job(self.user, "检索", 403, nightly=True)
        self.api(self.user, "doc", dict(name="x", body="x", kind="智能体"), 403)
        self.api(
            self.user,
            "console/import",
            dict(kind="技能", items=[dict(name="x", body="x")]),
            403,
        )
        jid = self.job(self.user, "检索")["id"]
        self.member("role", "读者", grants=[])
        self.assertFalse(s.work())
        self.assertEqual(self.api(self.user, "job/" + jid)["status"], "cancelled")
        self.member("disable")
        self.api(self.user, "state", status=401)
        fresh = self.member("enable")["token"]
        self.assertEqual(self.api(fresh, "state")["grants"], [])

    def test_account_requires_proof_and_revokes(self):
        ac = self.api(self.user, "account/create", {})["account"]
        self.api(ac, "account/change", dict(action="switch", tenant="blue"), 403)
        self.api(ac, "account/change", dict(action="add", token=self.blue))
        self.assertEqual(len(self.api(ac, "account/list")), 2)
        tok = self.api(ac, "account/change", dict(action="switch", tenant="blue"))[
            "token"
        ]
        self.assertEqual(self.api(tok, "state")["t"], "blue")
        self.api(tok, "account/create", {}, 401)
        new = self.api(ac, "account/change", dict(action="rotate"))["account"]
        self.api(tok, "state", status=401)
        self.api(ac, "account/list", status=401)
        tok = self.api(new, "account/change", dict(action="switch", tenant="red"))[
            "token"
        ]
        self.member("reset")
        self.api(tok, "state", status=401)
        self.assertEqual(len(self.api(new, "account/list")), 1)

    def test_sharing_rechecked_at_dispatch(self):
        self.settings(sharing=True)
        self.settings("blue", sharing=True)
        doc = self.api(
            self.blue, "doc", dict(kind="智能体", name="模板", body="共享内容")
        )["id"]
        url = "shares/change"
        k = self.api(self.blue, url, dict(action="offer", target="red", id=doc))["id"]
        self.api(self.user, url, dict(action="accept", id=k), 403)
        self.api(self.red, url, dict(action="accept", id=k))
        self.assertEqual(
            self.api(self.user, "shares/state")["incoming"][0]["name"], "模板"
        )

        def run():
            return self.api(
                self.user, url, dict(action="run", id=k, sid=self.session(self.user))
            )["id"]

        first = run()
        with patch("server.generate", return_value=("result", 12)) as send:
            self.assertTrue(s.work())
            self.assertEqual(self.api(self.user, "job/" + first)["status"], "done")
            self.assertTrue(send.called)
        self.assertEqual(self.info("red")["tokens"], 12)
        self.assertEqual(self.info("blue")["tokens"], 0)
        jid = run()
        self.api(self.blue, url, dict(action="revoke", id=k))
        self.assertFalse(s.work())
        self.assertEqual(self.api(self.user, "job/" + jid)["status"], "cancelled")
        self.api(
            self.user, url, dict(action="run", id=k, sid=self.session(self.user)), 403
        )

    def test_budget_cannot_be_relaxed_by_observe_mode(self):
        self.settings(daily=1)
        jid = self.job(self.user, "模型")["id"]
        with patch("server.generate") as send:
            self.assertTrue(s.work())
            send.assert_not_called()
        self.assertIn("平台日预算超额", self.api(self.user, "job/" + jid)["output"])
        self.settings(daily=0, lifetime=1)
        jid = self.job(self.user, "模型")["id"]
        self.assertTrue(s.work())
        self.assertIn("平台累计预算超额", self.api(self.user, "job/" + jid)["output"])
        self.settings(lifetime=0, models=[])
        self.job(self.user, "模型")
        with patch("server.generate") as send:
            self.assertTrue(s.work())
            send.assert_not_called()

    def test_sandbox_slots_and_resources(self):
        self.settings(slots=0)
        self.job(self.user, "代码", 403)
        self.settings(slots=1, cpu=2, memory=4)
        self.job(self.user, "代码")
        self.job(self.user, "代码")
        with s.db() as c:
            store = mt.tenant(c, "red")["store"]
        with mt.use(store):
            job = s.tick()
            self.assertIsNone(s.tick())
            with patch("server.sandbox", return_value=("ok", False)) as box:
                s.execute(job)
                cfg = box.call_args.args[0]
                self.assertEqual(
                    (cfg["cpu"], cfg["memory"], cfg["domain"]), (2, 4, "red.internal")
                )

    def test_legacy_migration(self):
        with s.db(True) as c:
            old = s.issue(c, "legacy", "owner", True)
        self.api(old, "doc", dict(kind="记忆库", name="memo", body="original"))
        jid = self.job(old, "检索")["id"]
        self.assertTrue(s.work())
        self.change("pause", "legacy")
        mt.migrate(s, "legacy")
        self.change("resume", "legacy")
        self.assertEqual(self.api(old, "state")["docs"][0]["body"], "original")
        self.assertIn("trace", self.api(old, "job/" + jid))
        self.assertTrue(self.info("legacy")["independent"])
        with s.db() as c:
            self.assertEqual(
                c.execute("select count(*) from members where t='legacy'").fetchone()[
                    0
                ],
                0,
            )

    def test_migrate_office_and_schedule(self):
        with s.db(True) as c:
            old = s.issue(c, "legacy", "owner", True)
        doc = self.api(old, "office/new", dict(name="报告", fmt="pdf", text="验收"))
        ref = self.api(old, "automation/save", dict(name="检查", body="核对"))
        self.api(old, "automation/publish", ref)
        self.api(old, "automation/plan", dict(ref, sid=self.session(old)))
        self.change("pause", "legacy")
        mt.migrate(s, "legacy")
        self.change("resume", "legacy")
        self.assertEqual(self.api(old, "office/" + doc["id"])["rev"], 1)
        self.assertEqual(self.api(old, "automation/state")["plans"][0]["sop"], ref["id"])
        self.assertEqual(self.api(self.red, "office/list")["files"], [])
        with s.db() as c:
            for table in ("office_files", "office_revs", "sop_versions", "timers"):
                self.assertEqual(c.execute("select count(*) from " + table).fetchone()[0], 0)

    def test_member_permissions_across_lazy_views(self):
        key = self.api(self.user, "doc", dict(kind="技能", name="规则", body="审核"))["id"]
        self.member("role", "读者", grants=["knowledge"])
        self.member("assign", role="读者")
        self.api(self.user, "office/list", status=403)
        self.api(self.user, "docs?kind=技能", status=403)
        self.api(self.user, "docs/" + key, status=403)
        self.assertEqual(self.api(self.user, "state?summary=true")["docs"], [])

    def test_shard_workspace_recovery(self):
        with s.db() as c:
            store = mt.tenant(c, "red")["store"]
        with mt.use(store), s.db(True) as c:
            c.execute("""insert into sandbox_workspaces(wid,binding,t,state)
                         values('orphan','key','red','running')""")
        self.client.__exit__(None, None, None)
        self.client = TestClient(s.app).__enter__()
        with mt.use(store), s.db() as c:
            self.assertEqual(c.execute("select state from sandbox_workspaces").fetchone()[0], "purge")

    def test_storage_and_file_isolation(self):
        self.settings(storage=1)
        data = b"x" * 1048576

        def upload(content):
            return self.client.post(
                "/api/files/upload",
                params={"name": "测试.txt"},
                content=content,
                headers={"Authorization": "Bearer " + self.user},
            )

        r = upload(data)
        self.assertEqual(r.status_code, 200, r.text)
        k = r.json()["id"]
        self.assertEqual(upload(b"!").status_code, 409)
        self.api(self.user, "doc", dict(kind="技能", body="x", name="a"), 409)
        self.assertEqual(self.api(self.blue, "files/list"), [])
        self.api(self.red, "files/download/" + k, status=403)
        self.api(self.blue, "files/remove/" + k, {}, 403)
        r = self.client.get(
            "/api/files/download/" + k, headers={"Authorization": "Bearer " + self.user}
        )
        self.assertEqual(r.content, data)
        self.assertIn("attachment", r.headers["content-disposition"])
        self.api(self.user, "files/remove/" + k, {})
        self.assertEqual(self.info("red")["bytes"], 0)

    def test_retire_owner(self):
        self.change("retire", owner="owner", confirm="red", status=409)
        other = self.change("owner", owner="other", confirm="red")["token"]
        self.change("retire", owner="owner", confirm="red")
        self.api(self.red, "state", status=401)
        self.assertEqual(self.info("red")["admins"], ["other"])
        self.assertEqual(self.api(other, "state")["admin"], 1)

    def test_named_sandbox_pool(self):
        path = Path(os.environ["CONFIG"])
        d = json.loads(path.read_text())
        d["red"]["sandbox_team"] = {"domain": "pool-red.internal"}
        path.write_text(json.dumps(d))
        self.change("edit", "blue", limits={"pool": "sandbox_team"}, status=422)
        self.settings(pool="sandbox_team")
        self.assertEqual(self.info("red")["pools"], ["sandbox_team"])
        self.job(self.user, "代码")
        with patch("server.sandbox", return_value=("yes", False)) as box:
            self.assertTrue(s.work())
            self.assertEqual(box.call_args.args[0]["domain"], "pool-red.internal")

    def test_concurrent_tenant_contexts(self):
        from concurrent.futures import ThreadPoolExecutor

        def write(pair):
            name, token = pair
            self.api(token, "doc", dict(kind="知识库", name=name, body=name))
            res = self.api(token, "state")
            self.assertEqual(res["t"], name)
            self.assertEqual({x["body"] for x in res["docs"]}, {name})

        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(write, [("red", self.red), ("blue", self.blue)] * 6))

    def test_directory_restart(self):
        self.api(self.user, "doc", dict(kind="知识库", name="x", body="persisted"))
        self.client.__exit__(None, None, None)
        self.client = TestClient(s.app).__enter__()
        self.assertEqual(self.api(self.user, "state")["docs"][0]["body"], "persisted")
        self.assertEqual(len(self.api(self.root, "platform/overview")["tenants"]), 2)

    def test_platform_reserves_before_concurrent_calls(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        self.settings(daily=2400)
        first = self.job(self.user, "模型")["id"]
        second = self.job(self.user, "模型")["id"]
        started, finish = Event(), Event()

        def send(*args):
            started.set()
            finish.wait(8)
            return "ok", 15

        with (
            patch("server.generate", side_effect=send) as model,
            ThreadPoolExecutor() as executor,
        ):
            worker = executor.submit(s.work)
            try:
                self.assertTrue(started.wait(4))
                self.assertGreater(self.info("red")["pending"], 2000)
                self.assertTrue(s.work())
                self.assertIn(
                    "平台日预算超额", self.api(self.user, "job/" + second)["output"]
                )
                self.assertEqual(model.call_count, 1)
            finally:
                finish.set()
            self.assertTrue(worker.result())
        self.assertEqual(self.api(self.user, "job/" + first)["status"], "done")
        self.assertEqual(self.info("red")["pending"], 0)
        self.assertEqual(self.info("red")["today"], 15)

    def test_model_access_revoked_after_populating_cache(self):
        sid = self.session(self.user)
        item = dict(sid=sid, kind="SOP", text="step", cache=True)
        with patch("server.generate", return_value=("ok", 10)):
            self.api(self.user, "jobs", item)
            self.assertTrue(s.work())
        self.settings(models=[])
        jid = self.api(self.user, "jobs", item)["id"]
        self.assertTrue(s.work())
        self.assertEqual(self.api(self.user, "job/" + jid)["status"], "error")
