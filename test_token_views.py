"""Regression checks for administrator-only projections, filters and query scope."""
import time
import unittest
from unittest.mock import patch

import server
import test_token_economy as suite
import token_governance as tg


class Views(unittest.TestCase):
    setUp = suite.Economy.setUp
    tearDown = suite.Economy.tearDown
    get = suite.Economy.get
    post = suite.Economy.post
    execute = suite.Economy.execute
    save = suite.Economy.save
    overview = suite.Economy.overview

    def test_projection_permissions(self):
        for path in ["overview?view="+view for view in
                     ("monitor","audit","quota","alerts","incidents","status")]+[
                         "analysis?panel=true", "events?issue=truncated"]:
            self.get("governance/"+path, 1, 403)
            self.assertEqual(self.client.get("/api/governance/"+path).status_code, 401)
        self.get("governance/overview?view=unknown", 0, 422)
        self.get("governance/events?issue=unknown", 0, 422)

    def test_monitor_consistent_and_scoped(self):
        self.save(action="alert", bindings={"b":{"department":"研发"}},
                  rules=[dict(scope="agent",name="模型",limit=900),
                         dict(scope="user",name="b",limit=20)])
        with patch("adapters.request", return_value=suite.reply()):
            self.execute("模型", "test")
        full = self.overview()
        def view(name, user=0):
            return self.get("governance/overview?view="+name, user)
        short = view("monitor")
        self.assertEqual(short["total"], full["total"])
        self.assertNotIn("audit",short)
        self.assertNotIn("bindings",short["policy"])
        self.assertNotIn("lifetime",short["today"])
        self.assertEqual(len(short["policy"]["rules"]),1)
        for key in ("ranking","series"):
            for a,b in zip(short[key],full[key],strict=True):
                self.assertEqual(a,{k:b[k] for k in a})
        self.assertEqual(view("quota")["today"], full["today"])
        self.assertEqual(view("quota")["policy"], full["policy"])
        self.assertEqual(view("audit")["audit"], full["audit"])
        self.assertEqual(view("audit",2)["audit"], [])
        self.assertEqual(view("monitor",2)["total"]["tokens"],0)
        for key,value in view("alerts")["total"].items():
            self.assertEqual(value,full["total"][key])
        self.assertEqual(view("status")["policy"], {"action":"alert"})

    def test_monitor_read_plan(self):
        with server.db() as c:
            sql = []
            c.set_trace_callback(sql.append)
            for name in ("audit","incidents","status"):
                sql.clear()
                tg.dashboard(c,"a",7,"agent",name)
                self.assertFalse(any("tg_calls" in line for line in sql))
            sql.clear()
            tg.dashboard(c,"a",7,"agent","monitor")
            self.assertFalse(any("tg_versions" in line or "total+reserved" in line for line in sql))
            # SQLite versions and statistics may change the textual plan.
            for index in ("tg_task_lookup","tg_tool_lookup"):
                columns = [r[2] for r in c.execute(f"PRAGMA index_info({index})")]
                self.assertEqual(columns, ["tenant","task","at"])

    def test_filters_match_local_statistics(self):
        self.save(optimize=True)
        with patch("adapters.request", side_effect=[suite.reply("length",None), RuntimeError(),
                                                    suite.reply(), suite.reply("length")]):
            jobs = [self.execute("模型", str(i),cache=True) for i in range(4)]
        self.post("telemetry/token", dict(event_id="external", task="job", user="b",
                  agent="A",model="M",input_tokens=7,output_tokens=2,status="error"))
        stats = self.get("governance/economy")["stats"]
        self.assertEqual((stats["calls"],stats["tokens"],stats["eligible"]),(4,72,4))
        self.assertIsNotNone(stats["mean_ms"])
        self.assertGreater(stats["held"],0)
        for issue,field,expected in (("failed","failures",[1]),("missing","missing",[0]),
                                     ("truncated","truncated",[0,3])):
            path = "governance/events?issue="+issue
            rows = self.get(path)
            self.assertEqual(len(rows),stats[field])
            self.assertCountEqual([x["task"] for x in rows],[jobs[i]["id"] for i in expected])
            self.assertEqual(self.get(path,2),[])
            self.assertEqual(self.get(path+"&task=absent"),[])
            self.assertEqual(self.get(path+"&offset="+str(len(rows))),[])

    def test_task_panel_retains_cost_and_tool_filter(self):
        with patch("adapters.request",return_value=suite.reply()):
            j=self.execute("SOP","x\ny")
            self.execute("模型","other")
        with server.db(True) as c:
            c.execute("UPDATE tg_tools SET state='error',reason='timeout'")
        query = "governance/analysis?task="+j["id"]
        full = self.get(query)
        panel = self.get(query+"&panel=true")
        for k in ("tokens","cost","repeated","agents","models","tools","reported","redundant"):
            self.assertEqual(panel[k],full[k])
        self.assertEqual(panel["tokens"],72)
        self.assertNotIn("tool_events",panel)
        self.assertEqual(self.get(query+"&panel=true",2)["tasks"],[])
        path="governance/overview?view=incidents&task="+j["id"]
        self.assertEqual(self.get(path)["tool_events"],full["tool_events"])
        self.assertTrue(all(x["task"]==j["id"] for x in self.get(path)["tool_events"]))
        self.assertEqual(self.get(path,2)["tool_events"],[])

    def test_midnight_and_minute_exact_boundaries(self):
        now=tg.midnight(time.time())+10
        with server.db(True) as c:
            p=tg.Policy()
            labels=tg.identity(p,"u","a","t","m")
            for age in (5,10,60,61):
                tg.insert(c,"a",str(age),now-age,labels,p,"local","ok",total=10)
            for age in (tg.MAX_HOLD,tg.MAX_HOLD+1):
                tg.insert(c,"a",str(age),now-age,labels,p,"local","pending",reserved=20)
            b=tg.budget_snapshot(c,"a",now,True)
            self.assertEqual((b["tokens"],b["pending"],b["minute"],b["lifetime"]),(20,20,40,60))

    def test_top_groups_match_full_with_colliding_task_names(self):
        now = time.time()
        with server.db(True) as c:
            p = tg.Policy()
            for i in range(80):
                labels = tg.identity(p,"u"+str(i%3),"a"+str(i%2),"j"+str(i%5),"m")
                for tenant in ("a","other"):
                    event = str(i)
                    tg.insert(c,tenant,event,now-(9*86400 if i==79 else 0),labels,p,"local",
                              "blocked" if i%11==0 else "ok",total=i)
                    tg.insights.record(c,tenant,event,dict(prompt=i if tenant=="a" else 999,
                                                         redundant=1))
        self.post("telemetry/token", dict(event_id="agent", task="job", user="b",
                  agent="A",model="M",input_tokens=701,output_tokens=2,tool="search"))
        full = self.get("governance/analysis")
        panel = self.get("governance/analysis?panel=true")
        self.assertEqual(panel["reported"], full["reported"])
        self.assertEqual(panel["reported"][0]["tokens"],703)
        self.assertEqual(len(panel["tasks"]),25)
        for row,original in zip(panel["tasks"],full["tasks"],strict=True):
            self.assertEqual(row,{k:original[k] for k in row})

    def test_legacy_hits_do_not_inflate_tracked_rate(self):
        with server.db(True) as c:
            p = tg.Policy()
            labels = tg.identity(p,"b","SOP","old","m")
            tg.insert(c,"a","legacy",time.time(),labels,p,"local","cached",saved=9)
        with patch("adapters.request",return_value=suite.reply()):
            self.execute("SOP","test",cache=True)
            self.execute("SOP","test",cache=True)
        stats = self.get("governance/economy")["stats"]
        self.assertEqual((stats["hits"],stats["tracked_hits"],stats["eligible"]),(2,1,2))
        self.assertEqual(stats["avoided"],45)

    def test_monitor_projection_cannot_replace_policy(self):
        self.save(paused=["b"],bindings={"b":{"department":"研发"}},
                  action="block",cache_seconds=0,output=155)
        before = self.overview()["policy"]
        preview = self.get("governance/overview?view=monitor")["policy"]
        self.post("governance/policy",preview,0,422)
        self.assertEqual(self.overview()["policy"],before)

    def test_legacy_client_preserves_new_settings_and_explicit_reset(self):
        current = self.save(simple_output=100, personal_cache=True, focus_excerpt=True,
                            cache_seconds=0)
        new_fields = ("simple_output","personal_cache","focus_excerpt","cache_seconds")
        legacy = {k:v for k,v in current.items() if k not in new_fields}
        legacy["output"] = 310
        saved = self.post("governance/policy",legacy)
        for key in new_fields:
            self.assertEqual(saved[key],current[key])
        self.assertEqual(self.overview()["audit"][0]["changes"],{"output":310})
        self.post("governance/policy",legacy,0,409)
        reset = self.save(**{k:getattr(tg.Policy(),k) for k in new_fields})
        self.assertEqual(reset["cache_seconds"],3600)
        self.assertFalse(reset["personal_cache"])

    def test_legacy_audit_excludes_new_defaults(self):
        legacy = tg.Policy(revision=1,output=200).model_dump_json(
            exclude={"simple_output","personal_cache","focus_excerpt","cache_seconds"})
        with server.db(True) as c:
            c.execute("INSERT INTO tg_policy VALUES('a',?)",(legacy,))
            c.execute("INSERT INTO tg_versions VALUES('a',1,?,'admin',?)",(time.time(),legacy))
        self.save(output=190)
        self.assertEqual(self.overview()["audit"][0]["changes"],{"output":190})

    def test_partial_usage_does_not_inflate_breakdown(self):
        responses = [dict(suite.reply(),usage={"completion_tokens":150}),
                     dict(suite.reply(),usage={"prompt_tokens":10,"completion_tokens":5,
                         "prompt_tokens_details":{"cached_tokens":11}})]
        with patch("adapters.request",side_effect=responses):
            self.assertIsNone(self.execute("模型","partial")["used"])
            self.assertEqual(self.execute("模型","valid")["used"],15)
        summary = self.overview()["total"]
        self.assertEqual((summary["tokens"],summary["input"],summary["output"]),(15,10,5))
        self.assertIsNone(summary["cache_read"])
