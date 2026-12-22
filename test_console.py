import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import server as s


class Console(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        cfg = Path(root.name) / "services.json"
        cfg.write_text(json.dumps({"demo": {
            "gateway": {"models": {"Qwen-Fast-local":"chat"}, "url":"https://127.0.0.1/v1"},
            "MCP":{"allowed":["lookup"],"tokenEnv":"TEST_MCP_KEY"}
        }}))
        for change in [patch.object(s,"DB",str(cfg.with_suffix(".db"))),
                       patch.dict(os.environ,CONFIG=str(cfg),WORKERS="0",TEST_MCP_KEY="test-value")]:
            change.start()
            self.addCleanup(change.stop)
        client=TestClient(s.app)
        self.client=client.__enter__()
        self.addCleanup(client.__exit__,None,None,None)
        with s.db(True) as c:
            self.users=[{"Authorization":"Bearer "+s.issue(c,*a)} for a in (
                ("demo","worker",0),("demo","admin",1),("second","worker",1),("demo","other",1))]
        self.sid=self.post("session",{})["id"]

    def post(self,path,body,user=0,status=200):
        res=self.client.post("/api/"+path,json=body,headers=self.users[user])
        self.assertEqual(res.status_code,status,res.text)
        return res.json()

    def state(self,user=0):
        res=self.client.get("/api/console/state",headers=self.users[user])
        self.assertEqual(res.status_code,200,res.text)
        return res.json()

    def save(self,kind,spec,user=0,status=200,**kw):
        return self.post("console/save",dict(kind=kind,name=kind,spec=spec,**kw),user,status)

    def launch(self,r,status=200,**kw):
        return self.post("console/launch",dict(id=r["id"],sid=self.sid,**kw),status=status)

    def test_versioned_runtime(self):
        config=dict(指令="first",任务="chat",引擎="模型",模型="Qwen-Fast-local")
        r=self.save("Harness 配置",config)
        deploy=self.save("智能体运行时",dict(配置=r["id"],并发上限=1))
        config["指令"]="next"
        r2=self.save("Harness 配置",config,**r)
        self.save("Harness 配置",config,status=409,**r)
        k=self.launch(deploy,text="hi")["id"]
        self.launch(deploy,429)
        with patch("server.generate",return_value=("reply",9)) as gen:
            self.assertTrue(s.work())
            self.assertIn("first",gen.call_args.args[-1])
        self.post("console/rollback",dict(kind="Harness 配置",target=1,**r2))
        self.assertEqual(self.state()["records"][0]["spec"]["指令"],"first")
        for i in (1,2):
            self.assertEqual(self.state(i)["records"],[])
            self.post("console/launch",dict(id=r["id"],sid=self.sid),i,403)
        self.post("console/rate",dict(model="Qwen-Fast-local",rate=10),1)
        self.assertEqual(self.state(1)["costs"][0]["amount"],0.00009)
        self.assertEqual(self.state(2)["recent"],[])
        self.assertEqual(self.state()["runs"][0]["job"],k)
        self.post("console/toggle",dict(kind="智能体运行时",**deploy))
        self.launch(deploy,403)

    def test_gateway_and_policy(self):
        spec=dict(服务="模型",每分钟任务数=1,状态="开放")
        self.save("网关",spec,0,403)
        gateway=self.save("网关",spec,1)
        job=dict(kind="模型",sid=self.sid,text="x")
        self.post("jobs",job)
        self.post("jobs",job,status=429)
        self.save("网关",dict(spec,状态="关闭"),1,**gateway)
        with patch("server.generate") as gen:
            s.work()
            gen.assert_not_called()
        self.save("告警管理",dict(范围="全部",指标="错误率 %",阈值=50,级别="严重"),1)
        alert=self.state(1)["alerts"][0]
        self.assertEqual(alert["value"],100)
        self.post("console/ack",{"id":alert["id"]},1)
        self.assertEqual(self.state(1)["alerts"][0]["ack"],"admin")
        self.assertNotIn("凭据管理",self.state()["schema"])
        pool=self.save("用户池管理",dict(成员=["worker"]),1)
        cred=self.save("凭据管理",dict(绑定服务="MCP"),1)
        self.assertNotIn("test-value",str(self.state(1)))
        who=self.save("智能体身份管理",dict(所有者="worker",凭据=cred["id"]),1)
        self.save("策略管理",dict(用户池=pool["id"],身份=who["id"],工具=["lookup"]),1)
        tool=self.save("工具集",dict(工具=["lookup"]))
        self.launch(tool,tool="lookup",arguments={})
        self.post("console/toggle",dict(kind="凭据管理",**cred),1)
        self.launch(tool,403,tool="lookup",arguments={})
        with patch("server.mcp_call") as fn:
            s.work()
            fn.assert_not_called()

    def test_experiment_review(self):
        obj=self.save("评测对象",dict(指令="answer"))
        self.save("数据中心",dict(样本=[]),status=422)
        ds=self.save("数据中心",dict(样本=[dict(input="hi",expected="yes")]))
        ev=self.save("评估器中心",dict(算法="exact_match",通过分数=100))
        exp=self.save("评估实验",dict(对象=obj["id"],数据=ds["id"],评估器=ev["id"]))
        launch=self.launch(exp)
        with patch("server.generate",return_value=("yes",5)):
            s.work()
        self.assertEqual(self.state()["runs"][0]["passed"],1)
        self.post("console/assign",dict(**launch,reviewer="other"),1)
        self.post("review",dict(**launch,verdict="通过"),1,403)
        self.post("review",dict(**launch,verdict="通过"),3)
        self.assertEqual(self.state()["runs"][0]["verdict"],"通过")

    def test_bulk_import(self):
        b=dict(kind="知识库",items=[dict(name="doc",body="a"),{}])
        self.post("console/import",b,status=422)
        b["items"].pop()
        self.post("console/import",b)
        with s.db() as c:
            self.assertEqual(c.execute("select count(*) from docs").fetchone()[0],1)

    def test_http_agent_model_grade(self):
        obj=self.save("评测对象",{"指令":"test","HTTP 服务":"https://example.org"},status=422)
        with patch("server.profiles",return_value={
            "eval_demo":{"url":"https://127.0.0.1/agent"},
            "gateway":{"models":{"Qwen-Reason-local":"review"}}}):
            obj=self.save("评测对象",{"指令":"test","HTTP 服务":"eval_demo"})
            ds=self.save("数据中心",dict(样本=[dict(input="a",expected="A")]))
            ev=self.save("评估器中心",dict(算法="模型评分",评分标准="含义相同",通过分数=90))
            scene=self.save("场景评测",dict(对象=obj["id"],数据=ds["id"],评估器=ev["id"]))
            self.launch(scene)
            with patch("server.request",return_value={"output":"a","tokens":8}) as http, \
                 patch("server.generate",return_value=("91",5)):
                s.work()
            self.assertEqual(http.call_args.kwargs["body"],{"input":"test\na"})
            run=self.state()["runs"][0]
            self.assertEqual((run["passed"],run["used"]),(1,13))

    def test_delivery_sandbox_and_runtime(self):
        self.save("DeliveryAI",dict(需求="a",验收标准="b",阶段="已交付"),status=422)
        delivery=self.save("DeliveryAI",dict(需求="a",验收标准="b",阶段="待规划"))
        self.launch(delivery)
        with patch("server.generate",return_value=("plan",2)), patch(
                "server.profiles",return_value={"gateway":{"url":"https://127.0.0.1/v1",
                                                           "models":{"Qwen-Reason-local":"plan"}}}):
            s.work()
        self.assertEqual(self.state()["runs"][0]["status"],"done")
        sandbox=self.save("沙箱模板库",dict(语言="Python",示例代码="print(42)"))
        self.launch(sandbox)
        with patch("server.sandbox",return_value=("42",False)) as run, patch(
                "server.profiles",return_value={"sandbox":{}}):
            s.work()
            self.assertEqual(run.call_args.args[-1]["text"],"print(42)")
        r=self.save("Harness 配置",dict(指令="text",任务="chat",引擎="检索"))
        key=self.save("智能体运行时",dict(配置=r["id"],并发上限=1))["id"]
        path="runtime/"+key+"/invoke"
        self.post(path,{"sid":self.sid},2,403)
        self.post(path,{"sid":self.sid})
        s.work()
        self.assertEqual(self.state()["runs"][0]["status"],"done")
        url="/api/console/history/"+key
        self.assertEqual(self.client.get(url,headers=self.users[2]).json(),[])
        self.assertEqual(self.client.get(url,headers=self.users[0]).json()[0]["rev"],1)
