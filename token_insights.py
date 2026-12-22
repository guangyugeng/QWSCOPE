"""Offline diagnostics. Store measurements, never prompt text or tool arguments."""
import datetime as dt
import json
import re

DAY = 86400
OFFSET = 28800

DDL = """
CREATE TABLE IF NOT EXISTS tg_details(
 tenant TEXT,event TEXT,session TEXT,turn TEXT,tool TEXT,metrics TEXT,
 PRIMARY KEY(tenant,event));
CREATE TABLE IF NOT EXISTS tg_tools(
 tenant TEXT,id TEXT,at REAL,user TEXT,agent TEXT,task TEXT,kind TEXT,name TEXT,
 digest TEXT,state TEXT,reason TEXT,request_bytes INTEGER,response_bytes INTEGER,
 latency INTEGER,revision INTEGER, PRIMARY KEY(tenant,id));
CREATE INDEX IF NOT EXISTS tg_tool_time ON tg_tools(tenant,at);
CREATE INDEX IF NOT EXISTS tg_tool_lookup ON tg_tools(tenant,task,at);
CREATE INDEX IF NOT EXISTS tg_tool_dup ON tg_tools(tenant,user,name,digest,at);
"""


def record(c, tenant, event, metrics, session=None, turn=None, tool=None):
    c.execute("INSERT INTO tg_details VALUES(?,?,?,?,?,?)",
              (tenant,event,session,turn,tool,json.dumps(metrics)))


def norm(text):
    return " ".join(text.split())


def order_candidates(query, items):
    """Local lexical reranking. Prefer exact phrases, then coverage and title hits."""
    terms = set(re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]", query.lower()))
    def relevance(x):
        title, text = x["name"].lower(), x["body"].lower()
        return (query.lower() in title + " " + text,
                sum(3*(t in title) + (t in text) for t in terms))
    return sorted(items,key=relevance,reverse=True)


def diagnostics(prompt, step, history, memory, matches, previous, skill):
    seen = {norm(step)}
    dupe = 0
    for s in [skill,previous[-4000:],*(x["body"] for x in [*matches,*memory]),
              *(q for q,a in history)]:
        if not s.strip():
            continue
        if norm(s) in seen:
            dupe += len(s.encode())
        seen.add(norm(s))
    return dict(prompt=len(prompt.encode()),instruction=len(step.encode()),redundant=dupe,
                candidates=len(matches)+len(memory),turns=len(history))


def cycle(c,tenant,labels,digest):
    # Stop the next action after two full, identical cycles (A A A or A B A B A).
    if not digest:
        return False
    history = [r[0] for r in c.execute("""SELECT fingerprint FROM tg_calls
        WHERE tenant=? AND user=? AND task=? AND source='local'
          AND state NOT IN ('blocked','cached') ORDER BY at DESC,rowid DESC LIMIT 8""",
        (tenant,labels['user'],labels['task']))]
    return any(len(history)>=2*k and history[:k]==history[k:2*k] and digest==history[k-1]
               for k in range(1,5))


def periods(c,t,now):
    today = dt.datetime.fromtimestamp(now+OFFSET,dt.timezone.utc).date()
    monday = today - dt.timedelta(days=today.weekday())
    def month(i):
        year,m = divmod(today.year*12+today.month-1-i,12)
        return dt.date(year,m+1,1)
    groups = dict(week=[monday-dt.timedelta(weeks=i) for i in reversed(range(12))],
                  month=[month(i) for i in reversed(range(12))])
    starts = [int(dt.datetime.combine(d,dt.time(),tzinfo=dt.timezone.utc).timestamp())-OFFSET
              for d in (groups['month'][0],groups['week'][0])]
    rows = list(c.execute("""SELECT date(at,'unixepoch','+8 hours') d,
        sum(total) tokens,sum(input) input,sum(output) output,
        sum(cache_read) cache_read,sum(cache_write) cache_write
        FROM tg_calls WHERE tenant=? AND at>=? GROUP BY d""",(t,min(starts))))
    result = {}
    for name,dates in groups.items():
        result[name]=[]
        for i,start in enumerate(dates):
            end=dates[i+1] if i<11 else today+dt.timedelta(days=1)
            matches=[r for r in rows if start.isoformat()<=r['d']<end.isoformat()]
            values={k:sum(r[k] or 0 for r in matches)
                    for k in ('tokens','input','output','cache_read','cache_write')}
            result[name].append(dict(label=start.isoformat(),bucket=i,**values))
    return result


def turns(c,t,start,session,offset):
    # A submitted job is one turn. SOP steps and evaluator calls stay together.
    return [dict(r) for r in c.execute("""
        WITH sessions AS (
          SELECT g.user,g.task,coalesce(j.sid,d.session) sid,coalesce(d.turn,g.task) turn,
            CASE WHEN g.source='external' THEN 'external' ELSE 'local' END origin,
            g.at,g.total,g.input,g.output,g.state,g.model,g.cache_read,g.cache_write,r.rate
          FROM tg_calls g LEFT JOIN jobs j ON g.source!='external' AND j.t=g.tenant AND j.id=g.task
          LEFT JOIN tg_details d ON d.tenant=g.tenant AND d.event=g.event
          LEFT JOIN tariffs r ON r.t=g.tenant AND r.model=g.model
          WHERE g.tenant=? AND g.at>=?
        )
        SELECT user,sid,turn,origin,min(at) at,count(distinct task) tasks,
          CASE WHEN count(distinct task)=1 THEN min(task) END task,
          group_concat(distinct model) models,sum(total) tokens,sum(input) input,sum(output) output,
          sum(cache_read) cache_read,sum(cache_write) cache_write,
          count(*) FILTER(WHERE state='blocked') blocked,
          sum(CASE WHEN rate IS NULL THEN total ELSE 0 END) unpriced,
          round(sum(total*rate)/1000000.0,6) cost
        FROM sessions WHERE (?='' OR sid=?) GROUP BY user,sid,turn,origin
        ORDER BY at DESC,user,sid,turn,origin LIMIT 51 OFFSET ?""",(t,start,session,session,offset))]


def tool_events(c,t,start,task):
    sql = """SELECT at,user,task,name,state,reason,latency,revision FROM tg_tools
        WHERE tenant=? AND at>=? AND (reason!='' OR state='error')"""
    args = (t,start)
    if task:
        sql += " AND task=?"
        args += (task,)
    return [dict(r) for r in c.execute(sql+" ORDER BY at DESC,rowid DESC LIMIT 50",args)]


def analysis(c,t,start,task,panel=False):
    args = (t,start,task) if task else (t,start)
    task_filter = " AND task=?" if task else ""
    details = " LEFT JOIN tg_details d ON g.tenant=d.tenant AND g.event=d.event"
    base = """ LEFT JOIN tariffs r ON g.tenant=r.t AND g.model=r.model
        WHERE g.tenant=? AND g.at>=?""" + task_filter
    def query(sql,tail='',with_details=True):
        join = details if with_details else ""
        return [dict(x) for x in c.execute(sql+" FROM tg_calls g"+join+base+tail,args)]
    fields=['prompt','instruction','redundant','candidates','turns','retained','selected',
            'compressed','dedup','reference_bytes','history_bytes','window','optimized']
    if panel:
        fields = ["prompt","redundant"]
    metrics=','.join(f"sum(json_extract(metrics,'$.{k}')) FILTER(WHERE g.state!='blocked') AS [{k}]" for k in fields)
    sums="""sum(g.total) tokens,sum(g.input) input,sum(g.output) output,
        round(sum(g.total*r.rate)/1000000.0,6) cost,
        sum(CASE WHEN r.rate IS NULL THEN g.total ELSE 0 END) unpriced,
        sum(g.trimmed) trimmed,count(*) FILTER(WHERE g.state='blocked') blocked"""
    result=query("SELECT "+sums+","+metrics+",count(*) records")[0]
    result['repeated']=c.execute("""SELECT coalesce(sum(n-1),0) FROM (
        SELECT count(*) n FROM tg_calls WHERE tenant=? AND at>=?""" + task_filter + """
          AND source='local' AND fingerprint IS NOT NULL AND state NOT IN ('blocked','cached')
          GROUP BY user,agent,fingerprint)""",args).fetchone()[0]
    order = " GROUP BY g.task,g.user,g.agent ORDER BY tokens DESC,g.task,g.user,g.agent LIMIT 25"
    if panel and not task:
        # Rank first. Parse details only for the displayed groups, keeping the
        # same tenant, time window, member and agent even for shared task IDs.
        top = "SELECT g.task,g.user,g.agent,"+sums+" FROM tg_calls g"+base+order
        result["tasks"] = [dict(r) for r in c.execute(
            "WITH top AS ("+top+") SELECT top.*,"+metrics+"""
            FROM top JOIN tg_calls g ON g.tenant=? AND g.task=top.task AND g.at>=?
              AND g.user=top.user AND g.agent=top.agent
            """+details+"""
            GROUP BY top.task,top.user,top.agent
            ORDER BY top.tokens DESC,top.task,top.user,top.agent""", (*args,t,start))]
    else:
        result["tasks"]=query("SELECT g.task,g.user,g.agent,"+sums+", "+metrics,order)
    result['models']=query("SELECT g.model,"+sums," GROUP BY g.model ORDER BY tokens DESC LIMIT 20",with_details=False)
    result['agents']=query("SELECT g.agent,"+sums," GROUP BY g.agent ORDER BY tokens DESC LIMIT 20",with_details=False)
    result['reported']=query("SELECT d.tool,"+sums,
        " AND g.source='external' AND d.tool IS NOT NULL GROUP BY d.tool ORDER BY tokens DESC LIMIT 50")
    result['tools']=[dict(r) for r in c.execute("""SELECT kind,name,count(*) requests,
        count(*) FILTER(WHERE state='blocked') blocked,
        count(*) FILTER(WHERE state='error') errors,
        sum(latency) latency,sum(request_bytes) request_bytes,sum(response_bytes) response_bytes
        FROM tg_tools WHERE tenant=? AND at>=?""" + task_filter + """
        GROUP BY kind,name ORDER BY requests DESC LIMIT 50""",args)]
    if not panel:
        result['tool_events'] = tool_events(c,t,start,task)
    return result
