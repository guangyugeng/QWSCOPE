"""Run from the project root with Playwright and local Chromium on the test host."""
import json
import os
import ssl
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import time
from urllib.request import build_opener, ProxyHandler

from playwright.sync_api import sync_playwright, expect


def verify(base, token, width, cfg):
    errors, submissions, outside = [], [], []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium"),
            headless=True,
        )
        page = browser.new_page(viewport={"width": width, "height": 850})
        page.set_default_timeout(10000)
        page.on("pageerror", lambda e: errors.append(str(e)))

        reads = []

        def intercept(route):
            request = route.request
            if not request.url.startswith(base + "/"):
                outside.append(request.url.split("/")[0])
                return route.abort()
            if request.url.startswith(base + "/api/state") and "summary=true" not in request.url:
                errors.append("unexpected full state")
            if request.url.startswith(base + "/api/docs/"):
                reads.append(request.url)
            if request.url == base + "/api/jobs":
                submissions.append(request.post_data_json)
            route.continue_()

        page.route("**/*", intercept)
        page.goto(base + "/user")
        page.locator("#token").fill(token)
        page.get_by_role("button", name="进入控制台 →").click()
        expect(page.locator("#modeStatus")).to_contain_text("无需模型")
        expect(page.locator("#modelOptions")).to_be_hidden()
        if width < 920:
            page.locator("header button").first.click()
        page.locator("nav summary").get_by_text("个人工作区", exact=True).click()
        page.locator("nav").get_by_text("知识库", exact=True).click()
        page.get_by_text("＋ 新建知识库", exact=True).click()
        page.locator("#name").fill("周报")
        content = "周五汇总进度 " + str(width) + "文档" * 200 + "未截断"
        page.locator("#body").fill(content)
        page.locator("dialog").get_by_text("保存", exact=True).click()
        expect(page.locator("main")).to_contain_text("周五汇总进度")
        expect(page.locator("#docList")).not_to_contain_text("未截断")
        assert not reads
        page.locator("#docList").get_by_text("查看", exact=True).click()
        expect(page.locator("dialog pre")).to_have_text(content)
        page.locator("#useDoc").click()
        expect(page.locator("#text")).to_have_value(content)
        assert len(reads) == 1
        page.locator("#text").fill("周报")
        page.locator("#kind").select_option(label="模型")
        page.locator("#single").check()
        page.locator("#cache").check()
        expect(page.locator("#rememberLabel")).to_be_hidden()
        expect(page.locator("#contextHint")).to_contain_text("一小时")
        expect(page.locator("#modeStatus")).to_contain_text("未配置模型")
        assert page.locator("main").evaluate("e => e.scrollWidth <= e.clientWidth + 1")
        page.get_by_text("运行 →", exact=True).click()
        expect(page.locator("#toast")).to_contain_text("尚未登记")
        assert not submissions
        page.locator("#kind").select_option(label="检索")
        page.get_by_text("运行 →", exact=True).click()
        expect(page.locator("dialog h2")).to_contain_text("完成", timeout=15000)
        expect(page.locator("dialog")).to_contain_text("周五汇总进度 " + str(width))
        assert len(submissions) == 1 and not submissions[0]["cache"]
        assert submissions[0]["context_mode"] == "conversation"
        page.locator("dialog").get_by_text("关闭", exact=True).click()
        page.reload()
        expect(page.locator("main")).to_contain_text("周五汇总进度")
        if width == 1366:
            verify_documents(page, reads)
            verify_gateway(page, cfg, submissions)
        page.locator("header").get_by_text("退出", exact=True).click()
        expect(page.locator("#token")).to_be_visible()
        assert not outside and not errors, (outside, errors)
        print(width, "px OK — login, document, mode selection, local job, result, logout")
        browser.close()


def verify_documents(page, reads):
    def navigate(name):
        page.locator("nav").get_by_text(name, exact=True).click()

    def personal(name):
        page.locator("nav summary").get_by_text("个人工作区", exact=True).click()
        navigate(name)

    navigate("应用广场")
    page.locator("#gSearch").fill("SQL")
    page.locator(".g-card").first.click()
    page.locator("#gName").fill("问数样例")
    instruction = "只读 SQL " + "示例" * 120
    page.locator("#gPrompt").fill(instruction)
    page.locator("#gExample").fill("订单")
    page.locator("#gSave").click()
    expect(page.locator("#gStatus")).to_contain_text("已创建")
    page.locator("#gTest").click()
    expect(page.locator("#text")).to_have_value(instruction + "\n订单")
    assert len(reads) == 1
    page.locator("select[onchange^=applyPreset]").select_option(label="问数样例")
    expect(page.locator("#text")).to_have_value(instruction)
    assert len(reads) == 2

    navigate("代码沙箱")
    page.get_by_text("内网模型写代码", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("可直接编辑和保存草稿")
    page.locator("#lang").select_option(label="Node.js")
    page.locator("#deps").fill("demo@1.0.0")
    code = "console.log(6*7)"
    editor = Path("static/editor/index.html").is_file()
    if editor:
        frame = page.frame_locator("#editor iframe")
        frame.locator(".monaco-editor .view-lines").first.click()
        page.keyboard.press("Control+a")
        code = "console.log(42 + 17)"
        page.keyboard.insert_text(code)
        expect(page.locator("#code")).to_have_value(code)
    else:
        print("SKIP Monaco keyboard test — static/editor/index.html absent")
    page.once("dialog", lambda dialog: dialog.accept("离线草稿"))
    page.get_by_text("保存草稿", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("草稿已保存")
    personal("代码草稿")
    page.route("**/api/docs/*", lambda route: route.abort("failed"), times=1)
    page.locator("#docList").get_by_text("查看", exact=True).click()
    expect(page.locator("dialog")).to_contain_text("正文读取失败")
    page.get_by_text("重新读取", exact=True).click()
    page.locator("#useDoc").click()
    expect(page.locator("#lang")).to_have_value("Node.js")
    expect(page.locator("#deps")).to_have_value("demo@1.0.0")
    expect(page.locator("#code")).to_have_value(code)
    if editor:
        expect(frame.locator(".monaco-editor .view-lines").first).to_contain_text("42 + 17")
        print("Monaco OK — typed, saved, reopened in real editor")
    assert len(reads) == 3
    print("Documents OK — summaries, gallery, Harness, detail retry and draft fields")


def verify_gateway(page, cfg, submissions):
    """Run through the live worker and HTTP adapter, with a local TLS fixture."""
    subprocess.run([".venv/bin/python", "-c",
                    "import sys; from test_server import loopback_certificate; "
                    "loopback_certificate(sys.argv[1])", str(cfg.parent)], check=True, timeout=20)
    ca = cfg.parent / "tls.crt"
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(ca, cfg.parent / "tls.key")
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompt = data["messages"][0]["content"]
            seen.append((self.path, data["model"], prompt))
            answer = "  " if prompt == "空响应" else "已处理"
            usage = None if prompt == "用量未知" else {"total_tokens": 17}
            body = json.dumps(dict(choices=[dict(message=dict(content=answer))], usage=usage)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def run(prompt, message, status="完成"):
        page.locator("#text").fill(prompt)
        page.get_by_text("运行 →", exact=True).click()
        expect(page.locator("dialog h2")).to_contain_text(status, timeout=15000)
        expect(page.locator("dialog")).to_contain_text(message)
        page.locator("dialog").get_by_text("关闭", exact=True).click()

    original = cfg.read_bytes()
    with HTTPServer(("127.0.0.1", 0), Handler) as gateway:
        gateway.socket = ctx.wrap_socket(gateway.socket, server_side=True)
        thread = threading.Thread(target=gateway.serve_forever, daemon=True)
        thread.start()
        try:
            profile = dict(url=f"https://127.0.0.1:{gateway.server_port}/v1",
                           ca=str(ca), models={"Qwen-Fast-local": "local-demo"})
            cfg.write_text(json.dumps(dict(trial=dict(gateway=profile))))
            page.locator("nav").get_by_text("首页", exact=True).click()
            page.locator("#kind").select_option(label="模型")
            page.locator("#task").select_option(label="chat")
            page.locator("#single").check()
            page.locator("#cache").check()
            run("固定请求", "模型调用尝试 1 次")
            run("固定请求", "模型调用尝试 0 次 · 缓存命中 1 次")
            assert seen == [("/v1/chat/completions", "local-demo", "固定请求")]
            run("用量未知", "已处理")
            run("用量未知", "模型调用尝试 1 次")
            run("空响应", "未返回有效正文", "失败")
            page.locator("#kind").select_option(label="SOP")
            count = len(submissions)
            page.locator("#text").fill("步骤\n" * 11)
            page.get_by_text("运行 →", exact=True).click()
            expect(page.locator("#toast")).to_contain_text("最多 10")
            assert len(submissions) == count
            run("第一步\n   \n\n第二步", "模型调用尝试 2 次")
            assert [p for _, _, p in seen] == [
                "固定请求", "用量未知", "用量未知", "空响应", "第一步", "已处理\n\n第二步"]
            print("HTTPS OK — cached repeat, unknown usage, empty reply, SOP limit and blank lines")
        finally:
            cfg.write_bytes(original)
            gateway.shutdown()
            thread.join(timeout=5)


def verify_queue(base, token, env):
    """Use actual API routes with the worker paused so races are deterministic."""
    requests, errors = [], []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium"),
            headless=True,
        )
        page = browser.new_page(viewport={"width": 1366, "height": 850})
        page.set_default_timeout(10000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        lose_detail = False

        def intercept(route):
            nonlocal lose_detail
            req = route.request
            if not req.url.startswith(base + "/"):
                errors.append("unexpected external URL")
                return route.abort()
            if req.url == base + "/api/jobs" and req.method == "POST":
                requests.append(req.headers["idempotency-key"])
                if len(requests) in (1, 4, 5):
                    # The server commits the job, but the client never gets the reply.
                    response = route.fetch()
                    assert response.status == 200
                    return route.abort("failed")
            if lose_detail and req.method == "GET" and "/api/job/" in req.url:
                lose_detail = False
                return route.abort("failed")
            route.continue_()

        def worker(code):
            subprocess.run([".venv/bin/python", "-c", "import server as s; s.mt.shard.set(s.os.environ['TRIAL_STORE']); " + code],
                           env=env, check=True, timeout=20)

        def rows():
            db = sqlite3.connect(Path(env["DB"] + ".tenants") / env["TRIAL_STORE"] / "tenant.db")
            try:
                return db.execute("select id,status from jobs order by rowid").fetchall()
            finally:
                db.close()

        page.route("**/*", intercept)
        page.goto(base + "/user")
        page.locator("#token").fill(token)
        page.get_by_role("button", name="进入控制台 →").click()
        page.locator("#text").fill("相同查询")
        run = page.get_by_text("运行 →", exact=True)
        title = page.locator("dialog h2")
        close = page.locator("dialog").get_by_text("关闭", exact=True)
        cancel = page.get_by_text("取消任务", exact=True)
        run.dblclick()
        expect(title).to_contain_text("排队中")
        assert len(requests) == 2 and len(set(requests)) == 1
        assert len(rows()) == 1
        first = rows()[0][0]
        cancel.click()
        expect(title).to_contain_text("已取消")
        expect(page.locator("#recentJobs")).to_contain_text("已取消")
        assert rows() == [(first, "cancelled")]

        # Retry starts a separate job only after explicit acknowledgement.
        page.once("dialog", lambda d: d.accept())
        page.get_by_text("重新执行", exact=True).click()
        expect(title).to_contain_text("排队中")
        assert len(rows()) == 2 and rows()[1][1] == "queued"
        second = rows()[1][0]
        assert first != second

        # Claim between displaying the queue and the server receiving cancellation.
        def lease(route):
            worker("assert s.tick() is not None")
            route.continue_()

        page.route("**/api/cancel", lease, times=1)
        with page.expect_response("**/api/cancel") as response:
            cancel.click()
        assert response.value.status == 409
        expect(page.locator("#jobFeedback")).to_contain_text("无法取消")
        expect(title).to_contain_text("运行中")
        expect(cancel).to_have_count(0)
        worker("""
with s.db() as c:
    row = c.execute("select * from jobs where status='running'").fetchone()
s.execute(row)
""")
        expect(title).to_contain_text("完成", timeout=15000)
        expect(page.locator("#recentJobs")).to_contain_text("没有匹配的记录")
        close.click()

        # Deliberate repeat with unchanged input must be accepted as a new action.
        run.click()
        expect(title).to_contain_text("排队中")
        assert len(requests) == 3 and requests[-1] != requests[0]
        assert len(rows()) == 3
        cancel.click()
        expect(title).to_contain_text("已取消")
        close.click()
        page.locator("nav").get_by_text("我的任务", exact=True).click()
        history = page.locator("#sessionJobs")
        expect(history.locator("tr")).to_have_count(4)
        expect(history).to_contain_text("没有匹配的记录")
        lose_detail = True
        history.locator("tr").filter(has_text="完成").get_by_text("查看 →").click()
        page.get_by_text("重新读取", exact=True).click()
        expect(title).to_contain_text("完成")
        expect(page.locator("dialog small").first).to_contain_text(second)
        assert len(rows()) == 3 and not errors, errors
        close.click()
        page.locator("nav").get_by_text("首页", exact=True).click()
        page.locator("#text").fill("连续两次响应丢失")
        run.click()
        check = page.get_by_text("核对提交", exact=True)
        expect(check).to_be_visible()
        assert len(requests) == 5 and requests[-1] == requests[-2]
        assert len(rows()) == 4
        lost = rows()[-1][0]
        assert page.evaluate("sessionStorage.pendingJobs") == requests[-1]
        page.reload()
        expect(check).to_be_visible()
        page.locator("#text").fill("连续两次响应丢失")
        page.once("dialog", lambda d: d.dismiss())
        run.click()
        expect(page.locator("#toast")).to_contain_text("未提交新任务")
        assert len(requests) == 5
        page.route("**/api/submissions/lookup", lambda route: route.abort("failed"), times=1)
        check.click()
        expect(page.locator("#receipts")).to_contain_text("核对失败")
        worker("assert s.work(); assert not s.work()")
        check.click()
        expect(title).to_contain_text("完成")
        expect(page.locator("dialog small").first).to_contain_text(lost)
        expect(check).to_have_count(0)
        assert len(rows()) == 4 and len(requests) == 5 and not errors, errors
        close.click()

        # Refusal by a proxy on replay does not negate the first commit.
        def proxy(route):
            if not hasattr(proxy, "key"):
                proxy.key = route.request.headers["idempotency-key"]
                assert route.fetch().status == 200
                return route.abort("failed")
            assert route.request.headers["idempotency-key"] == proxy.key
            route.fulfill(status=429, body="busy")

        page.route("**/api/jobs", proxy, times=2)
        run.click()
        expect(page.locator("#toast")).to_contain_text("HTTP 429")
        check.click()
        expect(title).to_contain_text("排队中")
        assert len(rows()) == 5
        expect(page.locator("dialog small").first).to_contain_text(rows()[-1][0])
        close.click()

        # A definitive rejection of a fresh request leaves the input editable.
        worker("""
with s.db(True) as c:
    row = c.execute("select * from jobs where status='queued'").fetchone()
    for _ in range(29):
        s.submit(c, row['t'], row['u'], s.Job.model_validate_json(row['body']))
""")
        run.click()
        expect(page.locator("#toast")).to_contain_text("队列已满")
        expect(run).to_be_enabled()
        expect(check).to_have_count(0)
        expect(page.locator("#text")).to_have_value("连续两次响应丢失")
        assert len(rows()) == 34 and not errors, errors
        print("Queue limit OK — proxy refusal after commit and fresh rejection at capacity")
        print("Recovery OK — two lost replies, reload, failed lookup, original result, no resubmit")
        print("Queue OK — double click, lost response, cancellation, retry, claim race, history")
        browser.close()


def run_server(queue=False):
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "services.json"
        cfg.write_text("{}")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = dict(os.environ, DB=tmp + "/test.db", CONFIG=str(cfg), PORT=str(port),
                   AGENTOPS_OTLP_URL="", WORKERS="0" if queue else "1")
        cmd = ["sh", "start.sh"]
        subprocess.check_output(cmd + ["admin", "trial", "owner"], env=env)
        with sqlite3.connect(env["DB"]) as directory:
            env["TRIAL_STORE"] = directory.execute(
                "select store from mt_tenants where t='trial'"
            ).fetchone()[0]
        users = {
            w: subprocess.check_output(cmd + ["user", "trial", "member" + str(w)],
                                       env=env, text=True).strip()
            for w in (1366, 390)
        }
        server = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL)
        try:
            url = "http://127.0.0.1:" + str(port)
            http = build_opener(ProxyHandler({}))
            for _ in range(100):
                try:
                    with http.open(url + "/user", timeout=1):
                        break
                except OSError:
                    if server.poll() is not None:
                        raise
                    time.sleep(0.1)
            else:
                raise TimeoutError("local server startup")
            if queue:
                verify_queue(url, users[1366], env)
            else:
                for width, token in users.items():
                    verify(url, token, width, cfg)
        finally:
            server.terminate()
            server.wait(timeout=10)


if __name__ == "__main__":
    run_server()
    run_server(queue=True)
