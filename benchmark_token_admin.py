"""Offline management API replay using an isolated test DB and synthetic records."""
import os

# The application constructs its trace exporter at import time. A replay must
# never inherit a deployment's collector destination.
if __name__ == "__main__":
    os.environ.pop("AGENTOPS_OTLP_URL", None)

import argparse
import json
from statistics import median
from time import perf_counter, process_time, time

import server
import test_token_economy
import token_governance as tg


def populate(count):
    now = time()
    with server.db(True) as c:
        policy = tg.Policy(bindings={f"u{i}": tg.Assignment(department="D", project="P")
                                     for i in range(100)})
        for i in range(51):
            policy.output = 100 + i
            tg.persist(c, "a", "admin", policy)
        c.execute("INSERT INTO tariffs VALUES ('a','model',2.5)")
        c.executemany("""INSERT INTO tg_calls
            (tenant,event,at,user,agent,task,department,project,model,source,state,
             total,input,output,latency,decision,revision,reason,fingerprint)
            VALUES('a',?,?,?,?,?,'D','P','model','local','ok',36,24,12,10,'allow',51,'',?)""",
            ((str(i), now - (i % 7)*86400, f"u{i%100}", f"A{i%20}", f"job{i//4}", str(i%200))
             for i in range(count)))
        metrics = json.dumps(dict(eligible=1, prompt=72, optimized=1, redundant=6,
                                  selected=1, reference_bytes=24, history_bytes=20))
        c.execute("INSERT INTO tg_details(tenant,event,metrics) SELECT tenant,event,? FROM tg_calls",
                  (metrics,))
        c.execute("""INSERT INTO tg_tools(tenant,id,at,user,task,name,kind,state,reason)
            SELECT tenant,event,at,user,task,'search','MCP',
            CASE WHEN rowid%50=0 THEN 'error' ELSE 'ok' END,'' FROM tg_calls""")


def replay(count, rounds, legacy):
    case = test_token_economy.Economy()
    case.setUp()
    full = "overview?days=7&group=agent"
    def view(name):
        return full if legacy else full + "&view=" + name
    paths = {
        "monitor": [view("monitor")],
        "quota": [view("quota")],
        "audit": [view("audit")],
        "incidents": [view("incidents"), "events?days=7"] + (["analysis?days=7"] if legacy else []),
        "analysis": [full, "analysis?days=7"] if legacy else ["analysis?days=7&panel=true"],
        "one_task": [full, "analysis?task=job0"] if legacy else ["analysis?task=job0&panel=true"],
        "economy": ["economy?days=7"],
    }
    try:
        populate(count)
        result = {}
        for name, urls in paths.items():
            def load():
                responses = [case.client.get("/api/governance/"+path, headers=case.headers[0])
                             for path in urls]
                for response in responses:
                    response.raise_for_status()
                return responses
            warm = load()
            data = warm[-1].json()
            if name == "monitor":
                case.assertEqual(data["total"]["tokens"], 36*count)
            elif name in ("analysis", "one_task"):
                case.assertEqual(data["tokens"], 36*(4 if name=="one_task" else count))
            elif name == "incidents":
                case.assertEqual(len(warm[1].json()), min(51,count))
                case.assertEqual(len((warm[-1] if legacy else warm[0]).json()["tool_events"]),
                                 min(count//50,50))
            elif name == "quota":
                case.assertEqual(data["today"]["lifetime"], 36*count)
            elif name == "audit":
                case.assertEqual(len(data["audit"]), 50)
            else:
                case.assertEqual(data["stats"]["tokens"], 36*count)
            elapsed, cpu = [], []
            for _ in range(rounds):
                a, b = perf_counter(), process_time()
                load()
                elapsed.append(1000*(perf_counter()-a))
                cpu.append(1000*(process_time()-b))
            result[name] = dict(requests=len(urls), response_bytes=sum(len(r.content) for r in warm),
                                wall_ms=round(median(elapsed),2), cpu_ms=round(median(cpu),2))
        return dict(synthetic_rows=count, rounds=rounds, legacy_requests=legacy, results=result)
    finally:
        case.tearDown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=10000)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--legacy", action="store_true", help="Replay R2 page request combinations")
    args = parser.parse_args()
    if args.rows < 4 or args.rounds < 1:
        parser.error("require rows >= 4 and rounds >= 1")
    print(json.dumps(replay(args.rows, args.rounds, args.legacy), indent=2))
