"""Optional Chromium smoke test. Run from repo root with Playwright and local Chromium."""

import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright


def browser_test(url, root):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM") or None)
        page = browser.new_page(viewport={"width": 1440, "height": 920})
        page.set_default_timeout(8000)
        errs = []
        page.on("pageerror", lambda err: errs.append(str(err)))
        page.on(
            "response",
            lambda r: (
                errs.append((r.status, r.url))
                if r.status >= 400 and "favicon" not in r.url
                else None
            ),
        )

        def btn(x):
            page.get_by_role("button", name=x, exact=True).first.click()

        def fill(k, v):
            page.locator(f"input[name={k}]").fill(v)

        def secret():
            token = page.locator("pre.secret").inner_text()
            btn("已保存")
            return token

        def create(tenant, label):
            btn("＋ 创建租户")
            fill("tenant", tenant)
            fill("owner", "owner")
            fill("label", label)
            fill("daily", "150000")
            page.check("[name=sharing]")
            btn("创建")
            return secret()

        def login(tok):
            page.goto(url + "/admin")
            if not page.locator("#token").count():
                btn("退出")
            page.fill("#token", tok)
            btn("进入控制台 →")
            page.get_by_text("租户总览", exact=True).first.wait_for()

        try:
            page.goto(url + "/platform")
            fill("access", root)
            btn("进入")
            suffix = secrets.token_hex(2)
            red = "red" + suffix
            blue = "blue" + suffix
            a = create(red, "技术研究院")
            b = create(blue, "装备保障中心")
            page.get_by_text("装备保障中心", exact=True).first.wait_for()

            btn("资源配置")
            fill("seats", "45")
            btn("确认")
            page.locator("dialog").wait_for(state="hidden")
            btn("资源监控")
            btn("平台审计")
            btn("租户管理")
            login(a)
            page.get_by_text("管理配置", exact=True).first.click()
            page.locator("nav button").filter(has_text="组织与权限").first.click()
            btn("＋ 新增成员")
            fill("name", "user")
            btn("确认")
            secret()
            page.locator("button[data-op=department]").first.click()
            fill("name", "研发")
            btn("确认")
            page.locator("button[data-op=role]").first.click()
            fill("name", "工程师")
            page.check("[value=knowledge]")
            page.check("[value=model]")
            btn("确认")
            btn("分配")
            page.select_option("[name=dept]", label="研发")
            page.select_option("[name=role]", label="工程师")
            btn("确认")
            page.locator("dialog").wait_for(state="hidden")

            page.locator("nav button").filter(has_text="共享智能体").first.click()
            page.get_by_text("收到的授权").wait_for()
            page.locator("nav button").filter(has_text="文件空间").first.click()
            btn("＋ 上传文件")
            page.locator("input[type=file]").set_input_files(
                {"name": "核对.txt", "mimeType": "text/plain", "buffer": b"AgentOps"}
            )
            btn("确认")
            with page.expect_download() as info:
                btn("下载")
            assert info.value.path().read_bytes() == b"AgentOps"
            btn("删除")
            btn("确认")
            page.locator("dialog").wait_for(state="hidden")
            btn("切换租户")
            btn("创建账号")
            secret()
            btn("切换租户")
            page.get_by_text("进入账号与租户列表 →").click()
            btn("＋ 关联租户")
            fill("token", b)
            btn("确认")
            page.get_by_text(blue, exact=True).wait_for()
            page.locator("tr").filter(has_text=blue).get_by_role(
                "button", name="进入", exact=True
            ).click()
            page.locator("header").get_by_text("装备保障中心", exact=False).wait_for()
            assert not errs, errs
            page.goto(url + "/platform")
            fill("access", root)
            btn("进入")
            btn("停用")
            btn("确认")
            page.locator("dialog").wait_for(state="hidden")
            btn("启用")
            btn("确认")
            page.locator("dialog").wait_for(state="hidden")
            assert not errs, errs
            print("Chromium UI OK")
        except Exception:
            print(errs)
            print(page.url)
            raise
        finally:
            browser.close()


def main():
    with tempfile.TemporaryDirectory() as tmp:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cfg = Path(tmp) / "config.json"
        cfg.write_text("{}")
        env = dict(
            os.environ,
            PORT=str(port),
            DB=str(Path(tmp) / "hub.db"),
            CONFIG=str(cfg),
            WORKERS="0",
            AGENTOPS_OTLP_URL="",
        )
        cmd = [sys.executable, "server.py"]
        root = subprocess.check_output(
            [*cmd, "platform", "ops"], env=env, text=True
        ).strip()
        proc = subprocess.Popen(cmd, env=env)
        try:
            for _ in range(100):
                if proc.poll() is not None:
                    raise RuntimeError("测试服务未启动")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise TimeoutError("测试服务启动超时")
            browser_test(f"http://127.0.0.1:{port}", root)
        finally:
            proc.terminate()
            proc.wait(10)


if __name__ == "__main__":
    main()
