"""Opt-in live smoke test. Creates real, temporary sandboxes on a staging service."""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

import server as s


def run(tenant):
    cfg = s.raw_profiles(tenant)["sandbox"]
    policy = {k: cfg[k][0] for k in ("OCI", "PyPI")}
    s.check_sources(cfg, policy)
    s.sandbox_runtime.settings(cfg)
    os.environ["WORKERS"] = "0"
    s.init()
    with s.db(True) as c:
        policy = dict(s.cfg(c, tenant)[1], **policy)
        c.execute("insert into configs values(?,1,?)", (tenant, s.dump(policy)))
        token = s.issue(c, tenant, "smoke", False)
    headers = {"Authorization": "Bearer " + token}

    def code(client, source, expected, mode):
        r = client.post("/api/jobs", headers=headers, json=dict(
            sid=sid, text=source, kind="代码", lang="Python"))
        r.raise_for_status()
        key = r.json()["id"]
        s.work()
        result = client.get("/api/job/" + key, headers=headers).json()
        if (result["status"], result["output"].strip(), result["workspace_mode"]) != (
            "done", expected, mode
        ):
            raise RuntimeError(f"工作区验收失败 {mode} / {result['status']}")
        print("已通过", mode)

    try:
        with TestClient(s.app) as client:
            sid = client.post("/api/session", headers=headers, json={}).json()["id"]
            code(client, "from pathlib import Path\nPath('probe').write_text('ok')\nprint('ready')",
                 "ready", "created")
            code(client, "print(open('probe').read())", "ok", "reused")
        with TestClient(s.app) as client:
            code(client, "print(open('probe').read())", "ok", "restored")
            if "officeImage" in cfg:
                r = client.post("/api/office/new", headers=headers,
                                json=dict(name="验收", fmt="docx", text="工作区检查"))
                r.raise_for_status()
                fid = r.json()["id"]
                r = client.get("/api/office/" + fid + "/page", headers=headers)
                if not r.content.startswith(b"\x89PNG"):
                    raise RuntimeError("办公预览失败")
                print("远程 Word 生成和预览通过")
    finally:
        with TestClient(s.app):
            with s.db(True) as c:
                c.execute("update sandbox_workspaces set state='purge',due=0")
            runtime = s.app.state.sandboxes
            asyncio.run_coroutine_threadsafe(runtime.sweep(), runtime.loop).result(90)
            with s.db() as c:
                pending = [r[0] for r in c.execute("select wid from sandbox_workspaces")]
            if pending:
                raise RuntimeError("请在测试集群核对并回收工作区 " + ", ".join(pending))
            print("测试工作区已清理")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[2] != "--live":
        sys.exit("仅用于测试集群，实际创建沙箱。使用 sandbox_check.py 租户名 --live")
    s.enforce()
    with tempfile.TemporaryDirectory() as root:
        s.DB = str(Path(root) / "check.db")
        run(sys.argv[1])
