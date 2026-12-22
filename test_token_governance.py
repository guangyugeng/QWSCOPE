import json
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

import server
import test_server
import token_governance as tg


class Governance(unittest.TestCase):
    setUp = test_server.API.setUp
    tearDown = test_server.API.tearDown
    get = test_server.API.get
    post = test_server.API.post
    execute = test_server.API.execute

    def report(self, **kw):
        return dict(dict(event_id="ext", task="t", user="b", agent="A", model="M",
                         input_tokens=70, output_tokens=30, cache_read=45, cache_write=10), **kw)

    def overview(self, group="agent", user=0):
        return self.get("governance/overview?group="+group, user)

    def save(self, **changes):
        return self.post("governance/policy",dict(self.overview()["policy"],**changes))

    def events(self):
        return self.get("governance/events")

    def test_admin_only(self):
        for path in ("/", "/user"):
            self.assertNotIn("token-admin", self.client.get(path).text)
        self.assertIn("token-admin/panel.js", self.client.get("/admin").text)
        for path in ("governance/events","governance/overview"):
            self.get(path,1,403)
            self.assertEqual(self.client.get("/api/"+path).status_code,401)
        self.post("governance/policy",{},1,403)
        self.post("telemetry/token",self.report(),1,403)
        self.post("telemetry/token",self.report(tenant="other"),0,422)
        self.post("governance/policy",dict(action="other"),0,422)
        self.post("governance/policy",dict(daily=-10),0,422)
        self.assertNotIn("token", self.get("state",1)["policy"])

    def test_idempotent_report_and_tenant_boundary(self):
        r = self.report(passed=True)
        self.assertTrue(self.post("telemetry/token",r)["accepted"])
        self.assertTrue(self.post("telemetry/token",r)["duplicate"])
        self.post("telemetry/token",dict(r,output_tokens=0),0,409)
        self.post("telemetry/token",dict(r,cache_read=80),0,422)
        self.assertEqual(self.overview(user=2)["total"]["tokens"],0)
        self.post("telemetry/token",r,2)
        d = self.overview("model")
        self.assertEqual(d["total"]["tokens"],100)
        self.assertEqual(d["total"]["cache_read"],45)
        self.assertEqual(d["ranking"][0]["name"],"M")
        self.assertEqual(d["total"]["passed"],1)
        self.assertEqual(len(self.events()),1)
        self.assertNotIn("fingerprint",self.events()[0])

    def test_binding_quota_and_audit(self):
        self.save(action="block",bindings={"b":{"department":"研发","project":"P"}},
                  rules=[{"scope":"department","name":"研发","limit":100}])
        self.post("governance/policy",{"revision":0},0,409)
        with patch("server.generate") as send:
            self.assertIn("部门超额",self.execute("模型")["output"])
            send.assert_not_called()
        self.assertEqual(self.overview("project")["ranking"][0]["name"],"P")
        self.assertEqual(self.overview()["audit"][0]["actor"],"admin")
        self.assertEqual(self.overview(user=2)["audit"],[])
        self.assertEqual(self.events()[0]["state"],"blocked")
        self.assertEqual(self.overview()["today"]["pending"],0)

    def test_actual_degradation_and_usage(self):
        self.save(action="degrade",task=360)
        raw = dict(choices=[{"message":{"content":"reply"}}],
                   usage=dict(prompt_tokens=20,completion_tokens=5,
                              prompt_tokens_details={"cached_tokens":9}))
        with patch("adapters.request",return_value=raw) as send:
            self.assertEqual(self.execute("模型")["used"],25)
            payload = send.call_args.args[2]
            self.assertEqual(payload["max_tokens"]+tg.estimate(payload["messages"][0]["content"]),360)
        self.assertEqual(self.events()[0]["decision"],"degrade")
        self.assertEqual(self.events()[0]["cache_read"],9)
        self.assertEqual(self.overview()["total"]["tokens"],25)

    def test_concurrent_preflight_reserves_and_settles(self):
        self.save(action="block",daily=2100)
        begun, finish = Event(),Event()
        def slow(*args):
            begun.set()
            finish.wait(5)
            return "ok",10
        with ThreadPoolExecutor() as pool:
            first = tg.Meter(server.db,"a","b","A","1")
            future = pool.submit(first.invoke,{},"M","1",slow)
            self.assertTrue(begun.wait(2))
            try:
                self.assertEqual(self.overview()["today"]["pending"],2081)
                with self.assertRaises(tg.Blocked):
                    tg.Meter(server.db,"a","b","A","2").invoke({},"M","2",slow)
            finally:
                finish.set()
            self.assertEqual(future.result(),("ok",10))
        self.assertEqual(self.overview()["today"]["pending"],0)
        self.assertEqual(self.overview()["total"]["tokens"],10)

    def test_failures_cache_and_unknowns(self):
        with patch("server.generate",side_effect=[("yes",13), ValueError(),("ok",None)]):
            self.execute("SOP",cache=True)
            self.execute("SOP",cache=True)
            self.execute("模型")
            self.execute("模型")
        t = self.overview()["total"]
        self.assertEqual((t["tokens"],t["saved"],t["errors"],t["missing"]),(13,13,1,1))
        self.assertEqual(self.overview()["today"]["pending"],0)
        self.assertEqual(len(self.get("governance/events?alerts=true")),2)

    def test_sop_round_cap_and_pause(self):
        self.save(action="block",rounds=1)
        with patch("server.generate",return_value=("ok",6)) as send:
            self.assertIn("任务轮次",self.execute("SOP","one\ntwo")["output"])
            self.save(paused=["b"])
            self.assertIn("暂停",self.execute("模型")["output"])
            self.save(paused=[])
            self.assertEqual(self.execute("模型")["status"],"done")
            self.assertEqual(send.call_count,2)

    def test_rolling_window_and_duplicate(self):
        self.save(action="block",repeats=1,minute=2130)
        meter=tg.Meter(server.db,"a","b","A","job")
        meter.invoke({},"M","q",lambda *_:("ok",80))
        with self.assertRaisesRegex(tg.Blocked,"重复请求"):
            meter.invoke({},"M","q",None)
        with self.assertRaisesRegex(tg.Blocked,"滚动分钟"):
            meter.invoke({},"M","z",None)
        with server.db(True) as c:
            c.execute("UPDATE tg_calls SET at=at-61")
        meter.invoke({},"M","q",lambda *_:("ok",2))
        self.assertEqual(self.overview()["total"]["tokens"],82)

    def test_midnight_and_task_persistence(self):
        now=tg.midnight(time.time())+1
        with patch("token_governance.time.time",return_value=now):
            self.post("telemetry/token",self.report())
            with server.db(True) as c:
                c.execute("UPDATE tg_calls SET at=at-2")
            self.assertEqual(self.overview()["today"]["tokens"],0)
            with server.db() as c:
                totals,_,_=tg.usage(c,'a',now,tg.identity(tg.Policy(),'b','A','t','M'),tg.Policy())
            self.assertEqual(totals["task"],100)
            self.assertEqual(totals["minute"],100)
            self.assertEqual(totals["daily"],0)

    def test_context_routing_and_quality(self):
        self.save(optimize=True,simple="Qwen-Reason-local",top_k=1)
        for name in ("知识1","知识2"):
            self.post("doc",dict(kind="知识库",name=name,body="检索内容"),1)
        with patch("server.generate",return_value=("42",19)) as send:
            self.execute("模型","检索")
            self.assertEqual(send.call_args.args[1],"Qwen-Reason-local")
            self.assertEqual(send.call_args.args[-1].count("检索内容"),1)
            self.execute("批量评测","计算",expected=json.dumps([dict(input="1",expected="42")]))
        t = self.overview()["total"]
        self.assertEqual((t["judged"],t["passed"],t["judged_tokens"]),(1,1,19))
        with server.db() as c:
            self.assertNotIn("检索内容",str([tuple(x) for x in c.execute("SELECT * FROM tg_calls")]))

    def test_warn_without_blocking(self):
        self.save(action="alert",daily=1)
        with patch("server.generate",return_value=("ok",13)):
            self.assertEqual(self.execute("模型")["status"],"done")
        self.assertEqual(self.events()[0]["decision"],"alert")
        self.assertEqual(self.overview()["total"]["alerts"],1)

    def test_forecast_preview_and_missing_usage(self):
        self.save(action="block",daily=2150)
        request=dict(user="b",agent="helper",model="M",task="job",input_budget=70)
        self.assertTrue(self.post("governance/evaluate",request)["allowed"])
        self.assertEqual(len(self.events()),0)
        with patch("server.generate",return_value=("ok",None)):
            self.execute("模型")
        self.assertFalse(self.post("governance/evaluate",request)["allowed"])
        self.assertEqual(self.overview()["today"]["tokens"],0)
        self.assertGreater(self.overview()["today"]["estimated"],2000)
        self.post("governance/evaluate",request,1,403)

    def test_spike_and_expired_hold(self):
        meter=tg.Meter(server.db,"a","b","A","job")
        for i in range(5):
            meter.invoke({},"M",str(i),lambda *_:("ok",15))
        meter.invoke({},"M","q",lambda *_:("ok",1200))
        self.assertIn("突增",self.events()[0]["reason"])
        with server.db(True) as c:
            tg.insert(c,"a","expired",time.time()-1801,meter.labels("M"),meter.p,
                      "local","pending",reserved=1000)
        server.tick()
        self.assertEqual(self.overview()["today"]["pending"],0)
        self.assertEqual(self.events()[-1]["state"],"expired")

    def test_scope_enforced_with_real_local_tls_server(self):
        self.save(action="block",output=120)
        test_server.API.test_http(self)
        rows = [r for r in self.events() if r["agent"]=="AgentScope"]
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]["input"],rows[0]["output"],rows[0]["total"]),(10,3,13))

    def test_history_idempotent(self):
        with server.db(True) as c:
            c.execute("DELETE FROM tg_meta")
            now=time.time()
            c.execute("""INSERT INTO jobs VALUES('legacy','a','b',?,?,'done',?,?,'',125,0,'M')""",
                      (self.sid, json.dumps(dict(kind="模型")),now,now))
        server.init()
        server.init()
        self.assertEqual(self.overview()["total"]["historical"],1)
        self.assertEqual(self.overview()["total"]["tokens"],125)
        self.assertEqual(self.events()[0]["session"],self.sid)
        self.assertEqual(self.overview(user=2)["total"]["tokens"],0)

    def test_admin_extension_order_and_admin_metrics(self):
        page=self.client.get("/admin").text
        self.assertTrue(page.index("/console.js")<page.index("/token-admin/panel.js")<page.index("/app.js"))
        self.post("telemetry/token",self.report())
        res=self.client.get("/metrics",headers=self.headers[0])
        self.assertIn('agentops_token_events{state="ok"} 1',res.text)

    def test_runtime_real_name_for_budget_and_trace(self):
        def save(kind,name,spec):
            return self.post("console/save",dict(kind=kind,name=name,spec=spec),1)["id"]
        harness=save("Harness 配置","分析",dict(指令="分析",引擎="模型",任务="chat",模型="Qwen-Fast-local"))
        runtime=save("智能体运行时","分析助手",dict(配置=harness,并发上限=2))
        self.save(action="block",rules=[dict(scope="agent",name="分析助手",limit=10)])
        key=self.post("runtime/"+runtime+"/invoke",dict(sid=self.sid,text="测试"),1)["id"]
        with patch("server.generate") as gen:
            server.work()
            gen.assert_not_called()
        entry=self.events()[0]
        self.assertEqual((entry["agent"],entry["task"],entry["state"]),("分析助手",key,"blocked"))
        self.assertIn("智能体超额",self.get("job/"+key)["output"])
        self.save(rules=[],optimize=True,simple="Qwen-Reason-local")
        self.post("runtime/"+runtime+"/invoke",dict(sid=self.sid,text="继续"),1)
        with patch("server.generate",return_value=("ok",7)) as gen:
            server.work()
            self.assertEqual(gen.call_args.args[1],"Qwen-Fast-local")

    def test_console_multi_model_billing(self):
        def save(kind,spec):
            return self.post("console/save",dict(kind=kind,name=kind,spec=spec),1)["id"]
        obj=save("评测对象",dict(指令="解答",模型="Qwen-Fast-local"))
        dataset=save("数据中心",dict(样本=[dict(input="问题",expected="答案")]))
        grade=save("评估器中心",dict(算法="模型评分",评分标准="准确",通过分数=90))
        exp=save("评估实验",dict(对象=obj,数据=dataset,评估器=grade))
        self.post("console/launch",dict(id=exp,sid=self.sid),1)
        with patch("server.generate",side_effect=[("答案",200),("92",100)]):
            server.work()
        for model,rate in (("Qwen-Fast-local",2),("Qwen-Reason-local",10)):
            self.post("console/rate",dict(model=model,rate=rate))
        result=self.overview("model")
        self.assertAlmostEqual(result["total"]["cost"],0.0014)
        self.assertEqual(result["total"]["judged_tokens"],200)
        self.assertEqual(result["ranking"][0]["passed"],1)
        self.assertIsNone(result["ranking"][1]["passed"])
        self.assertEqual(self.get("console/state")["summary"]["Token"],300)
        self.assertAlmostEqual(sum(x["amount"] for x in self.get("console/state")["costs"]),.0014)
        self.assertEqual(self.overview(user=2)["total"]["tokens"],0)

    def test_http_target_never_claims_degradation(self):
        self.save(action="degrade",task=300)
        meter=tg.Meter(server.db,"a","b","agent","key")
        with self.assertRaisesRegex(tg.Blocked,"HTTP"):
            meter.invoke({},"eval_local","hi",None,can_cap=False)
        self.assertEqual(self.events()[0]["decision"],"block")

    def test_analysis_and_turn_privacy(self):
        for path in ('analysis','turns','trends'):
            self.get('governance/'+path,1,403)
        self.save(optimize=True)
        for i in range(2):
            self.post("doc",dict(kind="知识库",name=str(i),body="内部文档"),1)
        with patch("server.generate",return_value=("ok",100)):
            j=self.execute("SOP","内部\n文档")
        t=self.get("governance/turns?session="+self.sid)
        self.assertEqual(len(t),1)
        self.assertEqual((t[0]["task"],t[0]["tokens"]),(j["id"],200))
        d=self.get("governance/analysis?task="+j["id"])
        self.assertEqual(d["tokens"],200)
        self.assertEqual(d["dedup"],2)
        self.assertGreater(d["redundant"],0)
        self.assertEqual(len(d["tools"]),2)
        self.assertEqual(self.get("governance/analysis",2)["tasks"],[])
        self.assertEqual(self.get("governance/turns",2),[])
        self.assertNotIn('内部文档',str(d))

    def test_calendar_week_and_month(self):
        from datetime import datetime
        now=datetime.fromisoformat("2026-06-01T00:00:01+08:00").timestamp()
        with patch("token_governance.time.time",return_value=now-2):
            self.post("telemetry/token",self.report())
        with patch("token_governance.time.time",return_value=now):
            self.post("telemetry/token",self.report(event_id='next',output_tokens=50))
            result=self.get('governance/trends')
            for rows in result.values():
                self.assertEqual(len(rows),12)
                self.assertEqual([r['tokens'] for r in rows[-2:]],[100,120])
                self.assertEqual(rows[-1]['label'],'2026-06-01')

    def test_external_tool_cost_and_turn(self):
        for i in range(2):
            self.post("telemetry/token",self.report(event_id=str(i),task=str(i),
                 session='demo',turn='1',tool='search'))
        self.assertEqual(self.get("governance/analysis")["reported"][0]["tokens"],200)
        turn=self.get('governance/turns?session=demo')[0]
        self.assertEqual((turn['tokens'],turn['tasks']),(200,2))
        self.post("telemetry/token",self.report(turn='1'),0,422)

    def test_lifetime_suspend_and_release(self):
        self.post("telemetry/token",self.report())
        with server.db(True) as c:
            c.execute('update tg_calls set at=at-86400')
        self.save(lifetime=120,auto_pause=True,action="block")
        with patch("server.generate",return_value=("ok",6)) as send:
            self.assertIn("全局累计超额",self.execute("模型")["output"])
            self.assertEqual(self.overview()['audit'][0]['actor'],'治理引擎')
            self.save(lifetime=0)
            self.assertIn("暂停",self.execute("模型")["output"])
            self.save(paused=[])
            self.assertEqual(self.execute("模型")["status"],"done")
            self.assertEqual(send.call_count,1)

    def test_cycle_and_rule_switches(self):
        self.save(action="block",duplicate_guard=False,task_warning=12,
                  rules=[dict(scope="user",name="b",limit=1,enabled=False)])
        with patch("server.generate",return_value=("ok",6)) as send:
            self.assertIn("任务循环",self.execute("SOP","A\nB\nA\nB\nA")["output"])
            self.assertEqual(send.call_count,4)
            self.assertIn("单任务高耗",self.events()[1]['reason'])
            self.save(loop_guard=False)
            self.assertEqual(self.execute("SOP","A\nB\nA\nB\nA")['status'],'done')

    def test_tool_governance_before_execution(self):
        self.save(tool_guard=True,tool_repeats=1,denied_tools=['expensive'])
        with patch('server.profiles',return_value={'MCP':{'allowed':['lookup','expensive']}}), \
             patch('server.mcp_call',return_value='value') as call:
            req='{"name":"lookup","arguments":{"a":"private"}}'
            self.assertEqual(self.execute('MCP',req)['status'],'done')
            self.assertIn("重复调用",self.execute('MCP',req)['output'])
            self.assertIn("禁用",self.execute('MCP','{"name":"expensive"}')['output'])
            self.assertEqual(call.call_count,1)
            self.save(tool_guard=False)
            self.assertEqual(self.execute('MCP',req)['status'],'done')
        d=self.get('governance/analysis')
        self.assertEqual(len(d['tool_events']),2)
        self.assertNotIn("private",str(d))
        self.assertEqual(self.overview()['total']['tool_blocked'],2)
        self.assertEqual(self.overview()['total']['tokens'],0)

    def test_context_dedup_compression_and_reranking(self):
        p=tg.Policy(optimize=True,top_k=1,simple_window=350)
        d={}
        content=tg.optimize_prompt(p,'设备维护','', '',[('昨天','答'*1000),('设备维护','旧')],
               [],[dict(name='低',body='设备'),dict(name='高',body='设备维护细则')],False,d)
        self.assertIn('细则',content)
        self.assertIn('历史摘要',content)
        self.assertNotIn('旧',content)
        self.assertLessEqual(tg.estimate(content),350)
        self.assertEqual(d['dedup'],1)
        p.compress=p.rerank=False
        content=tg.optimize_prompt(p,'设备维护','','',[('昨天','答'*1000)],[],
               [dict(name='低',body='设备'),dict(name='高',body='设备维护细则')],False)
        self.assertNotIn('细则',content)
        self.assertNotIn('历史摘要',content)

    def test_agent_invocation_cap_and_migration(self):
        with server.db(True) as c:
            old={'revision':1,'action':'block','rules':[{'scope':'agent','name':'SOP','limit':7000}]}
            c.execute('INSERT INTO tg_policy VALUES(?,?)',('a',json.dumps(old)))
            c.execute('INSERT INTO tg_versions VALUES(?,?,?,?,?)',('a',1,time.time(),'admin',json.dumps(old)))
        self.post('telemetry/token',self.report())
        server.init()
        server.init()
        d=self.overview()
        self.assertEqual(d['total']['tokens'],100)
        self.assertTrue(d['policy']['rules'][0]['enabled'])
        self.assertEqual(d['policy']['revision'],1)
        self.save(rules=[dict(scope='agent',name='SOP',limit=7000,calls_per_task=1)])
        with patch('server.generate',return_value=('ok',10)) as gen:
            self.assertIn('任务轮次',self.execute("SOP","甲\n乙")["output"])
            self.assertEqual(gen.call_count,1)
        self.post("governance/policy",dict(revision=2,rules=[
            dict(scope="department",name="D",limit=1,calls_per_task=1)]),0,422)

    def test_external_anomaly_and_disable(self):
        for i in range(5):
            self.post('telemetry/token',self.report(event_id=str(i)))
        self.post('telemetry/token',self.report(event_id='spike',output_tokens=3000))
        self.assertIn('突增',self.events()[0]['reason'])
        self.save(spike_guard=False,task_warning=1000)
        self.post('telemetry/token',self.report(event_id='off',output_tokens=60000))
        self.assertNotIn('突增',self.events()[0]['reason'])
        self.assertIn('单任务高耗',self.events()[0]['reason'])
