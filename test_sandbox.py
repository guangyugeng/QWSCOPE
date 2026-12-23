"""Real AgentScope + OpenSandbox clients against a loopback TLS protocol fixture.

No user code or package manager is executed by the fixture.
"""
import asyncio
import json
import os
import ssl
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
from agentscope.app.workspace_manager import OpenSandboxWorkspaceManager

import office_api
from email import policy
from email.parser import BytesParser
import sandbox_runtime as rt
import server as s
import test_server


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body=None, stream=False):
        self.send_response(code)
        self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
        self.end_headers()
        if body is not None:
            self.wfile.write((body if stream else json.dumps(body)).encode())

    def handle_request(self):
        f = self.server
        url = urlsplit(self.path)
        path = url.path
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        payload = {} if path.endswith("/files/upload") else json.loads(raw or b"{}")
        f.calls.append((self.command, self.path, payload))
        if self.headers.get("OPEN-SANDBOX-API-KEY") != "fixture":
            return self.reply(401, dict(code="unauthorized", message="missing key"))
        if path == "/v1/sandboxes":
            if self.command == "POST":
                key = "box-" + str(len(f.creates) + 1)
                f.creates.append(payload)
                box = dict(id=key, status=dict(state="Running"), entrypoint=["sh"],
                           metadata=payload["metadata"], image=payload["image"],
                           createdAt="2026-01-01T00:00:00Z")
                f.boxes[key] = box
                return self.reply(202, box)
            query = parse_qs(url.query)
            meta = parse_qs(query["metadata"][0])
            items = [b for b in f.boxes.values()
                     if b["metadata"][rt.META] == meta[rt.META][0]]
            return self.reply(200, dict(items=items, pagination=dict(
                page=1, pageSize=20, totalItems=len(items), totalPages=1, hasNextPage=False)))
        key = path.split("/")[3]
        box = f.boxes.get(key)
        if not box:
            return self.reply(404, dict(code="not_found", message="gone"))
        if "/endpoints/" in path:
            return self.reply(200, dict(endpoint=f"127.0.0.1:{f.server_port}/proxy/box/{key}"))
        if path.endswith("/ping"):
            return self.reply(200, {})
        if path.endswith("/files/upload"):
            mime = ("Content-Type: " + self.headers["Content-Type"] + "\r\n\r\n").encode()
            form = BytesParser(policy=policy.default).parsebytes(mime + raw)
            pairs = iter(form.iter_parts())
            for header, value in zip(pairs, pairs):
                name = Path(json.loads(header.get_payload(decode=True))["path"]).name
                f.files[name] = value.get_payload(decode=True)
            return self.reply(200, {})
        if path.endswith("/files/download"):
            name = Path(parse_qs(url.query)["path"][0]).name
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.end_headers()
            self.wfile.write(f.files[name])
            return
        if path.endswith("/command"):
            f.scripts.append(payload)
            # Run only the trusted bundled fixed-operation worker. Never
            # execute shell strings or uploaded programs from the fixture.
            if "exec python -I -B worker.py" in payload["command"]:
                assert f.files["worker.py"] == office_api.WORKER.read_bytes()
                spec = json.loads(f.files["request.json"])
                result = office_api.execute_worker(f.files["input"], spec)
                if isinstance(result, bytes):
                    f.files["page.png"] = result
                    meta = {"ok": True}
                elif isinstance(result, dict):
                    meta = result
                else:
                    f.files["output"], meta, f.files["preview"] = result
                f.files["result.json"] = json.dumps(meta).encode()
            if payload["command"].startswith("rm -rf -- /tmp/agentops-"):
                f.files.clear()
            output = f.answers.pop(0) if f.answers else "42"
            events = [dict(type="stdout", text=output, timestamp=1)]
            if f.end:
                events.append(dict(type="execution_complete", execution_time=1, timestamp=2))
            return self.reply(200, "".join("data: " + json.dumps(e) + "\n\n" for e in events), True)
        if path.endswith("/renew-expiration"):
            return self.reply(200, dict(expiresAt="2030-01-01T00:00:00Z"))
        if path.endswith("/pause") or path.endswith("/resume"):
            if f.fail_pause and path.endswith("/pause"):
                return self.reply(500, dict(code="busy", message="retry"))
            box["status"]["state"] = "Paused" if path.endswith("/pause") else "Running"
            return self.reply(202)
        if self.command == "DELETE":
            if f.fail_delete:
                return self.reply(500, dict(code="busy", message="retry"))
            del f.boxes[key]
            return self.reply(204)
        return self.reply(200, box)

    do_GET = do_POST = do_DELETE = handle_request


class Lifecycle(unittest.TestCase):
    setUpBase = test_server.API.setUp
    tearDown = test_server.API.tearDown
    certificate = test_server.API.certificate
    get = test_server.API.get
    post = test_server.API.post
    execute = test_server.API.execute

    def setUp(self):
        self.setUpBase()
        cert, key = self.certificate()
        f = self.provider = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        f.calls, f.creates, f.boxes, f.scripts = [], [], {}, []
        f.end, f.fail_delete = True, False
        f.files = {}
        f.answers = []
        f.fail_pause = False
        os.environ["OFFICE_LAYOUT"] = "text"
        os.environ["OFFICE_ISOLATION"] = "process"
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        f.socket = ctx.wrap_socket(f.socket, server_side=True)
        thread = threading.Thread(target=f.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        self.addCleanup(f.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(f.shutdown)
        os.environ["TEST_SANDBOX_KEY"] = "fixture"
        cfg = self.cfg["sandbox"]
        self.policy = {k: v[0] for k, v in cfg.items()}
        cfg.update(domain="127.0.0.1:%d" % f.server_port, ca=str(cert),
                   tokenEnv="TEST_SANDBOX_KEY")
        Path(os.environ["CONFIG"]).write_text(json.dumps({"a": self.cfg}))
        with s.db(True) as c:
            c.execute("insert into configs values('a',0,?)",
                      (s.dump(dict(s.cfg(c, "a")[1], **self.policy)),))

    def restart(self):
        self.client.__exit__(None, None, None)
        self.client = TestClient(s.app).__enter__()

    def sweep(self):
        runtime = s.app.state.sandboxes
        asyncio.run_coroutine_threadsafe(runtime.sweep(), runtime.loop).result(10)

    def code(self, mode, **kw):
        result = self.execute("代码", "print(42)", **kw)
        self.assertEqual(result["output"], "42", (result, self.provider.calls))
        self.assertEqual(result["workspace_mode"], mode)
        return result

    def test_reuse_and_restart(self):
        f = self.provider
        self.code("created")
        self.code("reused")
        self.assertEqual(len(f.creates), 1)
        self.assertIsInstance(next(iter(s.app.state.sandboxes.managers.values())),
                              OpenSandboxWorkspaceManager)
        self.assertEqual(f.creates[0]["networkPolicy"]["defaultAction"], "deny")
        self.assertEqual(f.creates[0]["resourceLimits"], {"cpu":"1", "memory":"1Gi"})
        self.assertEqual(f.scripts[0]["timeout"], 180000)
        self.assertIn("/workspace/agentops/files", f.scripts[0]["command"])
        self.assertEqual(len(f.scripts), 2)
        self.restart()
        self.assertEqual(f.boxes["box-1"]["status"]["state"], "Paused")
        self.code("restored")
        self.assertEqual(len(f.creates), 1)
        self.assertTrue(any("/resume" in url for _,url,_ in f.calls))
        f.boxes.clear()
        self.code("recreated")

    def test_scope_and_policy(self):
        self.code("created")
        self.code("created", deps="demo==1")
        self.code("reused", deps="demo==1")
        self.assertEqual(len(self.provider.creates), 2)
        self.assertIn("10.1.1.1", str(self.provider.creates[1]["networkPolicy"]))
        self.sid = self.post("session", {}, 1)["id"]
        self.code("created")
        self.assertEqual(len(self.get("sandboxes", 1)), 3)
        self.assertEqual(self.get("sandboxes", 2), [])
        wid = self.get("sandboxes", 1)[0]["wid"]
        self.post("sandboxes/release", {"wid":wid}, 2, 403)
        with s.db(True) as c:
            other = s.issue(c, "a", "other", 0)
        self.headers.append({"Authorization":"Bearer "+other})
        self.post("sandboxes/release", {"wid":wid}, 3, 403)
        self.assertEqual(self.get("sandboxes", 3), [])
        self.cfg["sandbox"]["PyPI"] = []
        Path(os.environ["CONFIG"]).write_text(json.dumps({"a": self.cfg}))
        self.assertEqual(self.execute("代码")["status"], "error")
        self.assertEqual(len(self.provider.scripts), 4)

    def test_idle_and_release_retry(self):
        self.code("created")
        with s.db(True) as c:
            c.execute("update sandbox_workspaces set due=0")
        self.sweep()
        row = self.get("sandboxes")[0]
        self.assertEqual(row["state"], "paused")
        self.code("restored")
        self.provider.fail_delete = True
        self.post("sandboxes/release", {"wid":row["wid"]}, 1)
        self.sweep()
        self.assertEqual(self.get("sandboxes")[0]["retries"], 1)
        self.provider.fail_delete = False
        self.restart()
        with s.db(True) as c:
            c.execute("update sandbox_workspaces set due=0")
        self.sweep()
        self.assertEqual(self.get("sandboxes"), [])
        self.assertFalse(self.provider.boxes)

    def test_incomplete_command_not_replayed(self):
        self.provider.end = False
        result = self.execute("代码")
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(len(self.provider.scripts), 1)
        self.assertEqual(self.get("sandboxes")[0]["state"], "purge")
        self.sweep()
        self.assertFalse(self.provider.boxes)

    def test_release_during_execution(self):
        self.code("created")
        row = self.get("sandboxes")[0]
        with s.db(True) as c:
            c.execute("update sandbox_workspaces set state='running',expires=0")
            c.execute("update jobs set status='running'")
        self.post("sandboxes/release", {"wid":row["wid"]}, 1, 409)
        self.restart()
        self.sweep()
        self.assertEqual(self.get("state", 1)["jobs"][0]["status"], "unknown")
        self.assertFalse(self.provider.boxes)
        self.assertEqual(len(self.provider.scripts), 1)

    def test_office_remote_roundtrip(self):
        cfg = self.cfg["sandbox"]
        cfg["officeImage"] = "10.1.1.1/office@sha256:" + "a" * 64
        Path(os.environ["CONFIG"]).write_text(json.dumps({"a":self.cfg}))
        self.assertEqual(self.get("office/list", 1)["isolation"], "opensandbox")
        for fmt in ("docx", "xlsx", "pptx", "pdf"):
            with self.subTest(fmt=fmt):
                fid = self.post("office/new", dict(name="会议", fmt=fmt, text="原文"), 1)["id"]
                doc = "office/" + fid
                self.get(doc, 2, 404)
                self.post(doc + "/edit", dict(base=1, text="追加内容"), 1)
                self.assertEqual(self.get(doc, 1)["rev"], 2)
                png = self.client.get("/api/" + doc + "/page", headers=self.headers[1])
                self.assertTrue(png.content.startswith(b"\x89PNG"), png.content[:200])
                self.assertEqual(self.provider.files, {})
                self.assertEqual(self.provider.creates[-1]["networkPolicy"]["defaultAction"], "deny")
                r = self.client.delete("/api/"+doc+"?base=2", headers=self.headers[1])
                self.assertEqual(r.status_code, 200)
                self.sweep()
                self.assertFalse(self.provider.boxes)
        self.assertEqual(len(self.provider.creates), 4)

    def test_invalid_office_config_fails_closed(self):
        self.cfg["sandbox"]["officeImage"] = "missing-digest"
        Path(os.environ["CONFIG"]).write_text(json.dumps({"a":self.cfg}))
        self.post("office/new", dict(name="会议", fmt="docx", text="原文"), 1, 503)
        self.assertFalse(self.provider.creates)

    def test_workspace_limit_and_timeout_cleanup(self):
        self.cfg["sandbox"]["maxWorkspaces"] = 1
        Path(os.environ["CONFIG"]).write_text(json.dumps({"a":self.cfg}))
        self.code("created")
        self.sid = self.post("session", {}, 1)["id"]
        self.assertIn("上限", self.execute("代码")["output"])
        with s.db(True) as c:
            c.execute("update sandbox_workspaces set expires=0")
        self.sweep()
        self.assertFalse(self.provider.boxes)
        self.code("created")

    def test_official_idle_sweeper_and_running_reattach(self):
        self.code("created")
        runtime = s.app.state.sandboxes
        wid, manager = next(iter(runtime.managers.items()))

        async def expire():
            async with manager.lease_workspace("owner", "agent", self.sid, wid) as ws:
                manager._cache[wid] = (ws, 0)
                await manager._sweep_once()
                self.assertIn(wid, manager._cache)
            await manager._sweep_once()

        asyncio.run_coroutine_threadsafe(expire(), runtime.loop).result(10)
        self.assertEqual(self.provider.boxes["box-1"]["status"]["state"], "Paused")
        self.restart()
        self.provider.boxes["box-1"]["status"]["state"] = "Running"
        self.code("restored")
        self.assertEqual(len(self.provider.creates), 1)

    def test_pause_failure_preserves_files_for_retry(self):
        self.code("created")
        self.provider.fail_pause = True
        with s.db(True) as c:
            c.execute("update sandbox_workspaces set due=0")
        self.sweep()
        self.assertEqual(self.get("sandboxes")[0]["retries"], 1)
        self.provider.fail_pause = False
        with s.db(True) as c:
            c.execute("update sandbox_workspaces set due=0")
        self.sweep()
        self.assertEqual(self.get("sandboxes")[0]["state"], "paused")
        self.code("restored")

    def test_second_scheduler_rejected(self):
        self.code("created")
        with self.assertRaises(BlockingIOError):
            with TestClient(s.app):
                self.fail("second scheduler was admitted")
        self.code("reused")

    def test_pin_install_cache_in_private_directory(self):
        # Exercise only a fixed test script and inert local installer stubs.
        import subprocess
        import tempfile
        import adapters

        for lang, dep in (("Python","abc==1"),("Node.js","abc@1"),("Java","a:b:1")):
            with self.subTest(lang=lang), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                for binary in ("python", "npm", "mvn", "node", "java"):
                    stub = root / binary
                    stub.write_text('#!/bin/sh\necho "$0 $*" >> "$RECORD"\n')
                    stub.chmod(0o700)
                record = root / "calls"
                env = dict(PATH=d + ":/usr/bin:/bin", RECORD=str(record))
                script = adapters.commands(lang, "pass", dep, "https://10.1.1.1/simple")
                script = script.replace("/workspace/agentops", d + "/agentops")
                for _ in range(2):
                    subprocess.run(["sh", "-c", script], check=True, env=env)
                self.assertEqual(len(record.read_text().splitlines()), 3)

    def test_live_check_script_against_fixture(self):
        import subprocess
        import sys

        self.provider.answers = ["ready", "ok", "ok"]
        self.cfg["sandbox"]["officeImage"] = "10.1.1.1/office@sha256:" + "a" * 64
        Path(os.environ["CONFIG"]).write_text(json.dumps({"a":self.cfg}))
        result = subprocess.run([sys.executable, "sandbox_check.py", "a", "--live"],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("远程 Word", result.stdout)
        self.assertFalse(self.provider.boxes)

    def test_concurrent_workers_serialize_session(self):
        import time

        os.environ["WORKERS"] = "2"
        self.restart()
        ids = [self.post("jobs", dict(kind="代码", text="print(42)", sid=self.sid), 1)["id"]
               for _ in range(2)]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            jobs = [self.get("job/" + job, 1) for job in ids]
            if all(j["status"] == "done" for j in jobs):
                break
            time.sleep(0.1)
        self.assertEqual([j["workspace_mode"] for j in jobs], ["created", "reused"])
        self.assertEqual(len(self.provider.creates), 1)
