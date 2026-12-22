import unittest, tempfile, os, json, datetime, subprocess, threading
from unittest.mock import patch
from fastapi.testclient import TestClient
import server as s, adapters, offline
from pathlib import Path


class API(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.old = s.DB
        s.DB = self.d.name + "/test.db"
        self.env = patch.dict(os.environ, WORKERS="0", CONFIG=self.d.name + "/cfg")
        self.env.start()
        self.cfg = {
            "gateway": {
                "url": "https://127.0.0.1/v1",
                "models": {
                    "Qwen-Fast-local": "qa",
                    "Qwen-Reason-local": "qb",
                    "Qwen-Coder-local": "qc",
                },
            },
            "sandbox": {
                "PyPI": ["https://10.1.1.1/simple"],
                "OCI": ["10.1.1.1/sandbox@sha256:" + "f" * 64],
            },
        }
        Path(os.environ["CONFIG"]).write_text(json.dumps({"a": self.cfg}))
        self.client = TestClient(s.app).__enter__()
        with s.db() as c:
            self.headers = [
                {"Authorization": "Bearer " + s.issue(c, *args)}
                for args in [("a", "admin", 1), ("a", "b", 0), ("other", "admin", 1)]
            ]
        self.sid = self.post("session", {}, 1)["id"]

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.env.stop()
        s.DB = self.old
        self.d.cleanup()

    def post(self, url, body, i=0, status=200):
        r = self.client.post("/api/" + url, json=body, headers=self.headers[i])
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def get(self, path, i=0, status=200):
        r = self.client.get("/api/" + path, headers=self.headers[i])
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def execute(self, kind, text="a", **kw):
        k = self.post("jobs", dict(kind=kind, text=text, sid=self.sid, **kw), 1)["id"]
        self.assertTrue(s.work())
        return self.get("job/" + k, 1)

    def test_users(self):
        self.assertEqual(self.client.get("/api/state").status_code, 401)
        self.post("member", {"name": "zzz"}, 1, 403)
        self.post("jobs", dict(sid=self.sid, kind="模型", text="x"), 2, 403)
        self.post("jobs", dict(sid=self.sid, kind="RSI", text="x"), 1, 403)
        self.post("doc", dict(kind="知识库", name="a", body="内部规定"), 1)
        self.assertEqual(self.get("state", 2)["docs"], [])
        j = self.execute("检索", "规定")
        self.assertIn("内部规定", j["output"])
        self.get("job/" + j["id"], 2, 403)
        self.assertEqual(
            {x["layer"] for x in j["trace"]}, {"Memory", "Knowledge", "Runtime"}
        )
        self.post("review", dict(id=j["id"], verdict="通过"))
        self.assertEqual(self.get("job/" + j["id"], 1)["reviews"][0]["verdict"], "通过")
        self.assertIn(
            "agentops_calls_total",
            self.client.get("/metrics", headers=self.headers[0]).text,
        )
        self.assertEqual(
            self.client.get("/metrics", headers=self.headers[1]).status_code, 403
        )

    def test_policy(self):
        body = dict(
            rev=0, start=22, end=6, load=70, limit=3, PyPI="https://10.1.1.1/simple"
        )
        self.post("config", body, 1, 403)
        self.post("config", dict(body, PyPI="https://8.8.8.8"), 0, 403)
        self.post("config", body)
        self.post("config", body, 0, 409)
        self.post("session", {}, 1)
        state = self.get("state", 1)
        self.assertNotIn("PyPI", state["policy"])
        self.assertEqual([x["rev"] for x in state["sessions"]], [1, 0])

    def test_night(self):
        self.post(
            "jobs",
            dict(sid=self.sid, kind="评测", text="ok", expected="ok", nightly=True),
            1,
        )
        now = datetime.datetime(2026, 12, 22, 16, tzinfo=datetime.timezone.utc)
        self.assertIsNone(s.tick(now, 95))
        self.assertIsNone(s.tick(now + datetime.timedelta(hours=10), 10))
        s.execute(s.tick(now, 10))
        self.assertIsNone(s.tick(now, 10))
        self.assertEqual(self.get("state")["jobs"][0]["preview"], "通过")

    def test_routing(self):
        with patch("server.generate", return_value=("ok", 17)) as call:
            a = self.execute("SOP", cache=True)
            b = self.execute("SOP", cache=True)
            self.assertEqual(a["status"], "done", a)
            self.assertEqual(b["saved"], 17)
            self.assertEqual(call.call_count, 1)
            self.assertEqual(
                self.execute("模型", task="code")["model"], "Qwen-Coder-local"
            )
            self.post("routing", dict(enabled=[], rev=0))
            self.assertEqual(self.execute("模型")["status"], "error")

    def test_optimization(self):
        with patch(
            "server.generate", side_effect=[("new", 5), ("wrong", 5), ("42", 7)]
        ) as call:
            result = self.execute(
                "提示词优化",
                expected=json.dumps(
                    [
                        dict(input="a", expected="1"),
                        dict(input="holdout", expected="42"),
                    ]
                ),
            )
            self.assertEqual(result["used"], 17)
            self.assertTrue(json.loads(result["output"])["improved"])
            self.assertNotIn("holdout", call.call_args_list[0].args[-1])

    def test_offline(self):
        with self.assertRaises(PermissionError):
            offline.endpoint("https://8.8.8.8")
        with self.assertRaises(ValueError):
            offline.endpoint("http://10.2.3.4")
        with patch(
            "offline.socket.getaddrinfo",
            return_value=[
                (0, 0, 0, 0, ("10.0.0.1", 443)),
                (0, 0, 0, 0, ("8.8.8.8", 443)),
            ],
        ):
            with self.assertRaises(PermissionError):
                offline.endpoint("https://example.invalid")
        self.assertEqual(self.execute("代码")["status"], "error")
        self.assertFalse(self.client.get("/services.json").is_success)

    def test_commands(self):
        for lang, body, command in [
            ("Python", "print(42)", "python"),
            ("Node.js", "console.log(42)", "node"),
            ("Java", "class Main {}", "java"),
        ]:
            script = adapters.commands(lang, body, "", "https://10.0.0.1/simple")
            self.assertIn(command, script)
            self.assertNotIn(body, script)
        with self.assertRaises(ValueError):
            adapters.commands("Python", "pass", "foo", "https://10.0.0.1")

    def test_sdk(self):
        import opensandbox
        import opensandbox.config
        from opensandbox.models.sandboxes import NetworkPolicy

        config = self.cfg["sandbox"]
        policy = {k: v[0] for k, v in config.items()}
        config.update(domain="10.0.0.1", tokenEnv="TEST_ONLY")
        with (
            patch.dict(os.environ, TEST_ONLY="test"),
            patch.object(opensandbox.SandboxSync, "create") as create,
        ):
            result = create.return_value.commands.run.return_value
            result.error = None
            result.exit_code = 0
            result.logs.stdout = []
            result.logs.stderr = []
            self.assertEqual(
                adapters.sandbox(
                    config, policy, dict(lang="Python", text="print(42)", deps="")
                ),
                ("", False),
            )
            self.assertEqual(
                create.call_args.kwargs["network_policy"].default_action, "deny"
            )
            create.return_value.kill.assert_called_once()

    def test_http(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import ssl
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        import ipaddress

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name(
            [x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, "localhost")]
        )
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(1)
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(
                x509.SubjectAlternativeName(
                    [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
                ),
                False,
            )
            .sign(key, hashes.SHA256())
        )
        f = Path(self.d.name) / "tls.crt"
        f.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        pem = Path(self.d.name) / "tls.key"
        pem.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )

        seen = []

        class Handler(BaseHTTPRequestHandler):
            def send_body(h, data):
                h.send_response(200)
                h.send_header("Content-Type", "application/json")
                h.end_headers()
                h.wfile.write(json.dumps(data).encode())

            def do_GET(h):
                seen.append((h.path, bool(h.headers.get("Authorization"))))
                if "/runs/" in h.path:
                    h.send_body(
                        dict(
                            optimizeRunId="r1",
                            optimizeTaskName="task",
                            status="Succeeded",
                            type="RSIOptimize",
                        )
                    )
                else:
                    h.send_body(dict(type="RSIOptimize"))

            def do_POST(h):
                raw = h.rfile.read(int(h.headers["Content-Length"]))
                if h.path == "/v1/traces":
                    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
                        ExportTraceServiceRequest,
                    )

                    msg = ExportTraceServiceRequest.FromString(raw)
                    seen.append(msg.resource_spans[0].scope_spans[0].spans[0].name)
                    h.send_response(200)
                    h.end_headers()
                    return
                data = json.loads(raw)
                if h.path.startswith("/agentspace/"):
                    seen.append((h.path, data, bool(h.headers.get("Authorization"))))
                    h.send_body(dict(optimizeRunId="r1"))
                    return
                if h.path == "/v1/chat/completions":
                    seen.append(h.headers.get("traceparent"))
                if h.path == "/mcp":
                    if "id" not in data:
                        h.send_response(202)
                        h.end_headers()
                        return
                    if data.get("method") == "initialize":
                        obj = dict(
                            protocolVersion=data["params"]["protocolVersion"],
                            capabilities={"tools": {}},
                            serverInfo=dict(name="local", version="1"),
                        )
                    elif data.get("method") == "tools/list":
                        obj = dict(
                            tools=[dict(name="hello", inputSchema={"type": "object"})]
                        )
                    else:
                        obj = dict(
                            content=[dict(type="text", text="tool-response")],
                            isError=False,
                        )
                    h.send_response(200)
                    h.send_header("Content-Type", "application/json")
                    h.end_headers()
                    h.wfile.write(
                        json.dumps(
                            dict(jsonrpc="2.0", id=data["id"], result=obj)
                        ).encode()
                    )
                    return
                if h.path != "/v1/chat/completions" or data["model"] != "qa":
                    h.send_error(400)
                    return
                h.send_response(200)
                h.send_header("Content-Type", "application/json")
                h.end_headers()
                h.wfile.write(
                    json.dumps(
                        dict(
                            id="unit",
                            object="chat.completion",
                            model="qa",
                            created=1,
                            choices=[
                                dict(
                                    index=0,
                                    finish_reason="stop",
                                    message=dict(role="assistant", content="internal"),
                                )
                            ],
                            usage=dict(
                                prompt_tokens=10, completion_tokens=3, total_tokens=13
                            ),
                        )
                    ).encode()
                )

        with HTTPServer(("127.0.0.1", 0), Handler) as srv:
            srv.timeout = 5
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(f, pem)
            srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
            threading.Thread(target=srv.handle_request, daemon=True).start()
            self.cfg["gateway"].update(
                url="https://127.0.0.1:%d/v1" % srv.server_port, ca=str(f)
            )
            Path(os.environ["CONFIG"]).write_text(json.dumps({"a": self.cfg}))
            j = self.execute("模型")
            self.assertEqual(j["output"].strip(), "internal", j)
            self.assertEqual(j["used"], 13)
            threading.Thread(target=srv.handle_request, daemon=True).start()
            response = self.execute("AgentScope")
            self.assertEqual(response["output"].strip(), "internal", response)
            self.assertEqual(response["used"], 13)

            self.cfg["MCP"] = dict(
                url="https://127.0.0.1:%d/mcp" % srv.server_port,
                ca=str(f),
                allowed=["hello"],
            )
            Path(os.environ["CONFIG"]).write_text(json.dumps({"a": self.cfg}))
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                self.assertIn(j["id"], seen[0])
                self.assertIn(response["id"], seen[1])
                j = self.execute("MCP", text='{"name":"hello"}')
                self.assertEqual(j["output"], "tool-response", j)
                self.assertEqual(
                    self.execute("MCP", text='{"name":"unlisted"}')["status"], "error"
                )
                import tracing, integrations

                url = "https://127.0.0.1:%d" % srv.server_port
                with patch.dict(
                    os.environ,
                    AGENTOPS_OTLP_URL=url + "/v1/traces",
                    AGENTOPS_OTLP_CA=str(f),
                ):
                    provider = tracing.create_provider()
                    try:
                        with provider.get_tracer("qa").start_as_current_span(
                            "test-export"
                        ):
                            pass
                        provider.force_flush()
                        self.assertIn("test-export", seen)
                    finally:
                        provider.shutdown()
                cfg = dict(
                    url=url,
                    ca=str(f),
                    idEnv="QA_KEY",
                    secretEnv="QA_SECRET",
                    privateVerified=True,
                    requireSandbox=False,
                    region="internal",
                    task="task",
                    workspace="lab",
                )
                with patch.dict(os.environ, QA_KEY="fixture", QA_SECRET="fixture"):
                    self.cfg["RSI"] = cfg
                    Path(os.environ["CONFIG"]).write_text(json.dumps({"a": self.cfg}))
                    self.post(
                        "config",
                        dict(rev=0, start=22, end=6, limit=2, load=70, rsi=True),
                    )
                    admin_session = self.post("session", {})["id"]
                    job = self.post(
                        "jobs",
                        dict(sid=admin_session, kind="RSI", text='{"dataset":"test"}'),
                    )["id"]
                    s.work()
                    submitted = self.get("job/" + job)
                    self.assertEqual(submitted["status"], "done", submitted["output"])
                    row = json.loads(submitted["output"])
                    self.get("agentloop/" + job, 1, 403)
                    self.assertEqual(
                        self.get("agentloop/" + job)["status"], "Succeeded"
                    )
                    seen.pop()
                    self.assertTrue(row["preview"])
                    self.assertIn("clientToken=" + job, seen[-1][0])
                    self.assertEqual(
                        seen[-1][1], dict(input={"dataset": "test"}, preview=True)
                    )
                    self.assertTrue(seen[-1][2])
                    self.assertEqual(
                        integrations.remote_run(cfg, "job-1", None, row["run"])[
                            "status"
                        ],
                        "Succeeded",
                    )
            finally:
                srv.shutdown()

    def test_reme(self):
        with patch("server.generate", return_value=("我是蓝队成员", 7)):
            self.assertEqual(
                self.execute("模型", "蓝队", remember=True)["status"], "done"
            )
        self.sid = self.post("session", {}, 1)["id"]
        row = self.execute("ReMe", "蓝队")
        self.assertIn("蓝队成员", row["output"])
        self.assertEqual(
            json.loads(self.execute("ReMe", "其他主题")["output"])["matches"], []
        )
        self.assertEqual(self.get("state", 2)["docs"], [])
        with patch("server.generate", return_value=("ok", 1)) as call:
            self.execute("模型", "蓝队")
            self.assertIn("我是蓝队成员", call.call_args.args[-1])
        self.post("docs", {"id": self.get("state", 1)["docs"][0]["id"]}, 1)
        self.assertEqual(
            json.loads(self.execute("ReMe", "蓝队")["output"])["matches"], []
        )

    def test_openjudge(self):
        j = self.execute("OpenJudge", "TEST", expected="test")
        self.assertFalse(json.loads(j["output"])["passed"])
        result = json.loads(
            self.execute("OpenJudge", "abc", expected="abc", method="char_overlap")[
                "output"
            ]
        )
        self.assertEqual(result["score"], 1)

    def test_trace(self):
        row = self.execute("检索", "数据")
        root = next(x for x in row["trace"] if x["layer"] == "Runtime")
        self.assertEqual(root["trace_id"], row["id"])
        self.assertIsNone(root["parent_id"])
        for child in row["trace"]:
            if child != root:
                self.assertEqual(child["parent_id"], root["span_id"])

    def test_private_rsi(self):
        import integrations

        with self.assertRaises(PermissionError):
            integrations.agentloop_client(dict(privateVerified=False))
        with self.assertRaises(PermissionError):
            integrations.agentloop_client(
                dict(privateVerified=True, url="https://8.8.8.8")
            )
        self.get("agentloop/unknown", 1, 403)

    def test_local_rsi(self):
        sid = self.post("session", {})["id"]
        cases = json.dumps(
            [
                dict(input="train", expected="yes"),
                dict(input="secret_h", expected="yes"),
            ]
        )
        with patch(
            "server.generate",
            side_effect=[
                (v, 2) for v in ("no", "candidate", "yes", "loser", "no", "no", "yes")
            ],
        ) as infer:
            k = self.post(
                "jobs",
                dict(sid=sid, kind="本地迭代", text="old", rounds=2, expected=cases),
            )["id"]
            s.work()
            r = self.get("job/" + k)
            self.assertEqual(r["status"], "done", r["output"])
            self.assertTrue(json.loads(r["output"])["improved"])
            self.assertEqual(r["used"], 14)
            self.assertNotIn("secret_h", str(infer.call_args_list[:5]))
            self.post("candidate", dict(id=k), 0, 403)
            self.post("review", dict(id=k, verdict="通过"))
            self.post("candidate", dict(id=k))
            self.assertEqual(self.get("state")["docs"][0]["body"], "candidate")

    def test_admin_sop_scope_and_validation(self):
        self.get("automation/state", 1, 403)
        args = dict(name="日报", body="检查\n\n 汇总 ")
        self.post("automation/save", args, 1, 403)
        for body in (" ", "x\n" * 11, "x" * 12001):
            self.post("automation/save", dict(args, body=body), status=422)
        ref = self.post("automation/save", args)
        self.assertEqual(self.get("automation/state", 2)["versions"], [])
        self.assertEqual(self.get("automation/state")["versions"][0]["body"], "检查\n汇总")
        self.post("automation/publish", ref, 2, 403)
        self.post("automation/plan", ref, status=409)
        self.post("automation/run", ref, status=409)
        self.post("automation/publish", ref)
        self.post("automation/plan", dict(ref, sid=self.sid), status=403)
        self.post("automation/run", dict(ref, sid=self.sid), status=403)
        sid = self.post("session", {})["id"]
        key = self.post("automation/run", dict(ref, sid=sid))["id"]
        with patch("server.generate", side_effect=[("结果一", 7), ("结果二", 9)]) as model:
            self.assertTrue(s.work())
            self.assertIn("结果一", model.call_args_list[1].args[2])
        job = self.get("job/" + key)
        self.assertEqual(job["used"], 16)
        self.assertIn("结果二", job["output"])
        self.assertEqual(self.get("automation/state")["runs"][0]["job"], key)
        self.assertEqual(self.get("automation/state", 2)["runs"], [])

    def test_automation_pinned_schedule(self):
        from concurrent.futures import ThreadPoolExecutor
        now = datetime.datetime.fromisoformat("2026-12-22T22:00:00+08:00")
        sid = self.post("session", {})["id"]
        ref = self.post("automation/save", dict(name="测试", body="旧内容"))
        self.post("automation/publish", ref)
        plan = self.post("automation/plan", dict(ref, sid=sid))
        self.post("automation/plan", dict(ref, sid=sid), status=409)
        self.post("automation/pause", plan, 2, 403)
        self.post("automation/pause", plan, 1, 403)
        self.post("automation/pause", plan)
        self.assertIsNone(s.tick(now, 0))
        self.post("automation/resume", plan)
        change = dict(ref, name="测试", body="新内容")
        v2 = self.post("automation/save", change)
        self.post("automation/save", change, status=409)
        self.post("automation/publish", v2)
        self.assertIsNone(s.tick(now, 70))
        with ThreadPoolExecutor(3) as workers:
            rows = [x for x in workers.map(lambda _: s.tick(now, 15), range(3)) if x]
        self.assertEqual(len(rows), 1)
        self.assertEqual(json.loads(rows[0]["body"])["text"], "旧内容")
        with patch("server.generate", return_value=("ok", 2)):
            s.execute(rows[0])
        s.init()
        self.assertIsNone(s.tick(now + datetime.timedelta(hours=3), 0))
        self.assertIsNone(s.tick(now + datetime.timedelta(hours=8), 0))
        info = self.get("automation/state")
        self.assertEqual(len(info["runs"]), 1)
        self.assertEqual(info["runs"][0]["day"], "2026-12-22")
        self.post("automation/disable", ref)
        self.post("automation/resume", plan, status=409)
        self.post("automation/trigger", plan, status=409)
        self.assertIsNone(s.tick(now + datetime.timedelta(days=1), 0))
        self.post("automation/publish", ref)
        self.assertFalse(self.get("automation/state")["plans"][0]["enabled"])
        self.post("automation/resume", plan)
        self.assertTrue(s.tick(now + datetime.timedelta(days=1), 0))
        self.post("automation/cancel", plan)
        info = self.get("automation/state")
        self.assertFalse(info["plans"])
        self.assertEqual(len(info["runs"]), 2)

    def test_member_timer_controls(self):
        plan = self.post("jobs", dict(sid=self.sid, kind="评测", text="私有输入",
                                     expected="私有输入", nightly=True), 1)
        self.assertNotIn("私有输入", str(self.get("automation/state")))
        self.post("automation/trigger", plan, status=403)
        self.post("automation/pause", plan)
        self.assertFalse(self.get("state", 1)["timers"][0]["enabled"])
        self.post("automation/resume", plan)
        now = datetime.datetime.fromisoformat("2026-12-23T01:00:00+08:00")
        with patch("server.submit", side_effect=s.HTTPException(429, "队列已满")):
            self.assertIsNone(s.tick(now, 0))
        self.assertEqual(self.get("automation/state")["plans"][0]["problem"], "队列已满")
        s.execute(s.tick(now, 0))
        info = self.get("automation/state")
        self.assertIsNone(info["plans"][0]["problem"])
        self.assertEqual(info["runs"][0]["u"], "b")
        self.assertEqual(info["runs"][0]["status"], "done")
        self.post("automation/cancel", plan)
        self.assertEqual(self.get("state", 1)["timers"], [])

    def test_automation_policy_independence(self):
        self.post("config", dict(rev=0, PyPI="https://10.1.1.1/simple"))
        args = dict(start=23, end=4, load=61, limit=2, rev=1)
        self.post("automation/policy", args, 1, 403)
        for bad in (dict(end=23), dict(limit=0), dict(load=True), dict(start=24)):
            self.post("automation/policy", {**args, **bad}, status=422)
        self.post("automation/policy", args)
        self.post("automation/policy", args, status=409)
        self.assertEqual(self.get("state")["policy"]["PyPI"], "https://10.1.1.1/simple")
        self.post("config", dict(rev=2))
        self.assertEqual(self.get("automation/state")["policy"]["load"], 61)
        self.assertEqual(self.get("automation/state", 2)["policy"]["load"], 70)

    def test_manual_trigger_keeps_daily_window(self):
        sid = self.post("session", {})["id"]
        ref = self.post("automation/save", dict(name="例行", body="检查"))
        self.post("automation/publish", ref)
        plan = self.post("automation/plan", dict(ref, sid=sid))
        key = self.post("automation/trigger", plan)["id"]
        now = datetime.datetime.fromisoformat("2026-12-23T01:00:00+08:00")
        with patch("server.generate", return_value=("ok", 3)):
            manual = s.tick(now, 90)
            self.assertEqual(manual["id"], key)
            s.execute(manual)
            s.execute(s.tick(now, 0))
        records = self.get("automation/state")["runs"]
        self.assertEqual([r["day"] for r in records], ["2026-12-22", None])
        self.assertTrue(all(r["timer"] == plan["id"] for r in records))

    def test_existing_timer_upgrade(self):
        # Reproduce the pre-automation six-column table from a previous installation.
        with s.db(True) as c:
            c.execute("drop table timers")
            c.execute("create table timers(id text primary key,t text,u text,sid text,body text,last text)")
            body = s.Job(kind="评测", sid=self.sid, text="ok", expected="ok", nightly=True)
            c.execute("insert into timers values(?,?,?,?,?,?)",
                      ("legacy", "a", "b", self.sid, body.model_dump_json(), "2026-12-22"))
        s.init()
        s.init()
        plan = self.get("automation/state")["plans"][0]
        self.assertEqual(plan["last"], "2026-12-22")
        self.assertTrue(plan["enabled"])
        now = datetime.datetime.fromisoformat("2026-12-23T00:00:00+08:00")
        self.assertIsNone(s.tick(now, 0))
        s.execute(s.tick(now + datetime.timedelta(days=1), 0))
        self.assertEqual(self.get("automation/state")["runs"][0]["timer"], "legacy")
