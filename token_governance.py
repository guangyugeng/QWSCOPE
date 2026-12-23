"""Tenant-scoped model accounting. Never persist request or response text here."""
import hashlib
import json
import time
import uuid
import token_insights as insights
import tenancy as mt
import token_economy as economy
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from opentelemetry import trace

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Count = Annotated[int, Field(ge=0, le=10**12)]
Quota = Annotated[int, Field(ge=1, le=10**12)]
DAY = 86400
OFFSET = 8 * 3600
DIMENSIONS = {"user":"成员", "department":"部门", "project":"项目", "agent":"智能体"}
MAX_HOLD = 1800


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Assignment(Strict):
    department: Label = "未分配"
    project: Label = "未分配"


class Rule(Strict):
    scope: Literal["user","department","project","agent"]
    name: Label
    limit: Quota
    enabled: bool = True
    calls_per_task: int | None = Field(None,ge=1,le=500)

    @model_validator(mode="after")
    def valid_calls(self):
        if self.calls_per_task is not None and self.scope!="agent":
            raise ValueError("calls_per_task only applies to agents")
        return self


class Policy(Strict):
    revision: Count = 0
    action: Literal["observe","alert","degrade","block"] = "observe"
    lifetime: Count = 0
    auto_pause: bool = False
    loop_guard: bool = True
    duplicate_guard: bool = True
    spike_guard: bool = True
    task_warning: Count = 0
    tool_guard: bool = False
    tool_repeats: int = Field(2,ge=1,le=100)
    denied_tools: list[Label] = Field(default_factory=list,max_length=200)
    compress: bool = True
    deduplicate: bool = True
    rerank: bool = True
    dynamic: bool = True
    routing: bool = True
    simple_output: int = Field(0,ge=0,le=2048)
    personal_cache: bool = False
    cache_seconds: int = Field(3600,ge=0,le=3600)
    focus_excerpt: bool = False
    simple_window: int = Field(4096,ge=256,le=64000)
    daily: Quota = 100000000
    minute: Quota = 2000000
    task: Quota = 200000
    user: Quota = 5000000
    department: Quota = 50000000
    project: Quota = 50000000
    agent: Quota = 20000000
    warning: int = Field(80, ge=1, le=100)
    spike: Quota = 16000
    repeats: int = Field(4, ge=1, le=100)
    rounds: int = Field(32, ge=1, le=500)
    context: int = Field(16000, ge=256, le=64000)
    output: int = Field(2048, ge=1, le=2048)
    optimize: bool = False
    top_k: int = Field(5, ge=0, le=20)
    retrieval: int = Field(1600, ge=0, le=16000)
    simple: str = Field("", max_length=120)
    complex: str = Field("", max_length=120)
    bindings: dict[Label, Assignment] = Field(default_factory=dict, max_length=2000)
    rules: list[Rule] = Field(default_factory=list, max_length=2000)
    paused: list[Label] = Field(default_factory=list, max_length=1000)

    @model_validator(mode="after")
    def unique(self):
        if len({(r.scope, r.name) for r in self.rules}) != len(self.rules):
            raise ValueError("duplicate quota")
        return self


class Preview(Strict):
    user: Label
    agent: Label
    task: Label
    model: Label
    input_budget: Quota
    simple_chat: bool = False
    output_budget: int = Field(2048, ge=1, le=2048)


class Report(Strict):
    event_id: Label
    session: Label | None = None
    turn: Label | None = None
    tool: Label | None = None
    user: Label
    agent: Label
    model: Label
    task: Label
    department: Label | None = None
    project: Label | None = None
    input_tokens: Count
    output_tokens: Count
    cache_read: Count = 0
    cache_write: Count = 0
    latency_ms: Count | None = None
    status: Literal["ok","error"] = "ok"
    passed: bool | None = None

    @model_validator(mode="after")
    def check_cache(self):
        if self.turn and not self.session:
            raise ValueError("turn requires session")
        if self.cache_read + self.cache_write > self.input_tokens:
            raise ValueError("cache must be included in input")
        return self


def init(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS tg_policy(
      tenant TEXT PRIMARY KEY, body TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS tg_versions(
      tenant TEXT, revision INTEGER, at REAL, actor TEXT, body TEXT,
      PRIMARY KEY(tenant,revision));
    CREATE TABLE IF NOT EXISTS tg_calls(
      tenant TEXT, event TEXT, at REAL, user TEXT, department TEXT, project TEXT,
      agent TEXT, task TEXT, model TEXT, source TEXT, revision INTEGER,
      fingerprint TEXT, state TEXT, decision TEXT, reason TEXT,
      reserved INTEGER DEFAULT 0, total INTEGER DEFAULT 0,
      input INTEGER, output INTEGER, cache_read INTEGER, cache_write INTEGER,
      saved INTEGER DEFAULT 0, trimmed INTEGER DEFAULT 0, latency INTEGER,
      passed INTEGER, PRIMARY KEY(tenant,event));
    CREATE INDEX IF NOT EXISTS tg_time ON tg_calls(tenant,at);
    CREATE INDEX IF NOT EXISTS tg_task ON tg_calls(tenant,user,task);
    CREATE INDEX IF NOT EXISTS tg_task_lookup ON tg_calls(tenant,task,at);
    CREATE INDEX IF NOT EXISTS tg_baseline ON tg_calls(tenant,agent,model,at);
    CREATE INDEX IF NOT EXISTS tg_pending ON tg_calls(tenant,state,at);
    CREATE INDEX IF NOT EXISTS tg_lease ON tg_calls(at) WHERE state='pending';
    CREATE INDEX IF NOT EXISTS tg_repeat ON tg_calls(tenant,user,fingerprint,at);
    CREATE TABLE IF NOT EXISTS tg_meta(version INTEGER PRIMARY KEY);
    """)
    c.executescript(insights.DDL)
    c.execute("CREATE INDEX IF NOT EXISTS tg_tool_lease ON tg_tools(at) WHERE state='pending'")
    # Import pre-upgrade completed jobs once. Never recreate per-call splits.
    if c.execute("INSERT OR IGNORE INTO tg_meta VALUES(1)").rowcount:
        c.execute("""INSERT INTO tg_calls(tenant,event,at,user,department,project,agent,
                    task,model,source,revision,state,decision,reason,total,saved)
              SELECT j.t,'history:'||j.id,j.updated,j.u,'未分配','未分配',
                 coalesce(json_extract(l.meta,'$.name'),json_extract(j.body,'$.kind')),
                 j.id,coalesce(nullif(j.model,''),'未知'),'history',0,
                 CASE WHEN j.status='error' THEN 'error' WHEN j.used IS NULL THEN 'missing'
                      WHEN j.used=0 THEN 'cached' ELSE 'ok' END,
                 'history','',coalesce(j.used,0),coalesce(j.saved,0)
              FROM jobs j LEFT JOIN launches l ON l.job=j.id
              WHERE j.status IN ('done','error') AND (j.used>0 OR j.saved>0 OR j.used IS NULL)
              AND NOT EXISTS (SELECT 1 FROM tg_calls g WHERE g.tenant=j.t AND g.task=j.id)""")


def expire(c, now):
    c.execute("UPDATE tg_tools SET state='error',reason='执行超时' WHERE state='pending' AND at<?",(now-MAX_HOLD,))
    c.execute("""UPDATE tg_calls SET state='expired',reserved=0,reason='预留超时，需核对用量'
                 WHERE state='pending' AND at<?""", (now-MAX_HOLD,))


def policy(c, tenant):
    row = c.execute("SELECT body FROM tg_policy WHERE tenant=?", (tenant,)).fetchone()
    return Policy.model_validate_json(row[0]) if row else Policy()


def midnight(now):
    return int((now + OFFSET) // DAY) * DAY - OFFSET


def fingerprint(text):
    return hashlib.sha256(text.encode()).hexdigest()


def estimate(text):
    # Conservative request budget, including a framing allowance. Never billed.
    return len(text.encode("utf-8")) + 32


def optimize_prompt(p, step, skill, previous, history, memory, matches, complex_task, metrics=None):
    """Use local lexical ranking and extractive compression. Preserve current instructions."""
    window = p.context if complex_task or not p.dynamic else min(p.context,p.simple_window)
    seen = {insights.norm(step)}
    keep = []
    dedup = compressed = shifted = 0
    for is_prior,item in ((False,skill),(True,previous[-4000:])):
        if not item:
            continue
        if p.deduplicate and insights.norm(item) in seen:
            dedup += 1
            continue
        if is_prior:
            # Trim prior results before touching the current command or skill.
            available=window-estimate("\n".join([*keep,step]))-1
            if available<=0:
                continue
            item=item.encode()[-available:].decode("utf8","ignore")
        seen.add(insights.norm(item))
        keep.append(item)
    prompt = "\n".join([*keep,step])
    room = max(0,window-estimate(prompt))
    references,turns = [],[]
    left = min(room//2,p.retrieval)
    candidates = [*matches,*memory]
    if p.rerank:
        candidates = insights.order_candidates(step,candidates)
    for item in candidates:
        body = item['body'].strip()
        key = insights.norm(body)
        if not body:
            continue
        if p.deduplicate and key in seen:
            dedup += 1
            continue
        seen.add(key)
        if len(references)>=p.top_k or left<=20:
            continue
        prefix="参考资料 · "+item["name"]+"\n"
        size=left-1-len(prefix.encode())
        if p.focus_excerpt:
            text, moved = economy.excerpt(body,step,size)
            shifted += int(moved)
        else:
            text=body.encode()[:max(0,size)].decode("utf8","ignore")
        if text.strip():
            piece=prefix+text
            references.append(piece)
            left-=len(piece.encode())+1
            room-=len(piece.encode())+1
    for question,answer in history:
        key=insights.norm(question)
        if p.deduplicate and key in seen:
            dedup+=1
            continue
        seen.add(key)
        turn="历史提问 · "+question+"\n历史回答 · "+answer
        if len(turn.encode())+1>room:
            if not p.compress or room<48:
                continue
            short="历史摘要 · "+question[:72]+" → "+answer[:120]
            turn=short.encode()[:room-5].decode("utf8","ignore")+"…"
            compressed+=1
        turns.append(turn)
        room-=len(turn.encode())+1
    if metrics is not None:
        metrics.update(window=window,retained=len(turns),selected=len(references),dedup=dedup,
            compressed=compressed,optimized=1,shifted=shifted,
            reference_bytes=sum(len(x.encode()) for x in references),
            history_bytes=sum(len(x.encode()) for x in turns))
    return "\n".join([*references,*reversed(turns),prompt])


def choose(p, choices, complex_task):
    if not choices:
        raise LookupError("No eligible intranet models")
    preferred = p.complex if complex_task else p.simple
    names = [x["model"] for x in choices]
    return preferred if p.optimize and p.routing and preferred in names else names[0]


def identity(p, user, agent, task, model, department=None, project=None):
    a = p.bindings.get(user, Assignment())
    return dict(user=user, agent=agent, task=task, model=model,
                department=department or a.department, project=project or a.project)


def usage(c, tenant, now, labels, p):
    # Count pending work across clock boundaries until completion or lease expiry.
    day = midnight(now)
    where = """tenant=? AND (at>=? OR (state='pending' AND at>=?))
               AND (state!='pending' OR at>=?)"""
    fields = ["sum(CASE WHEN at>=? OR state='pending' THEN total+reserved ELSE 0 END)",
              "sum(CASE WHEN at>? OR state='pending' THEN total+reserved ELSE 0 END)"]
    args = [day, now-60]
    for key in DIMENSIONS:
        fields.append(f"sum(CASE WHEN {key}=? AND (at>=? OR state='pending') THEN total+reserved ELSE 0 END)")
        args.extend([labels[key],day])
    rows = c.execute("SELECT " + ",".join(fields) + " FROM tg_calls WHERE " + where,
                     (*args, tenant, min(day, now-60), now-MAX_HOLD, now-MAX_HOLD)).fetchone()
    totals = dict(zip(["daily","minute",*DIMENSIONS], [n or 0 for n in rows]))
    task, rounds = c.execute("""SELECT sum(total+reserved), count(*) FROM tg_calls
        WHERE tenant=? AND user=? AND task=? AND state NOT IN ('blocked','cached')
        AND (state!='pending' OR at>=?)""",
        (tenant,labels["user"],labels["task"],now-MAX_HOLD)).fetchone()
    totals["task"] = task or 0
    limits = {key:getattr(p,key) for key in totals}
    if p.lifetime:
        totals["lifetime"]=c.execute("""SELECT coalesce(sum(total+reserved),0) FROM tg_calls
            WHERE tenant=? AND (state!='pending' OR at>=?)""",(tenant,now-MAX_HOLD)).fetchone()[0]
        limits["lifetime"]=p.lifetime
    for rule in p.rules:
        if rule.enabled and labels[rule.scope] == rule.name:
            limits[rule.scope] = rule.limit
    return totals, limits, rounds


def decide(c, t, now, labels, p, size, output, digest):
    reason,_=mt.budget(c,t,now,labels["model"],size+output)
    if reason:
        return "block",reason,output
    if labels["user"] in p.paused:
        return "block", "成员已暂停", output
    if p.action == "observe":
        return "allow", "", output
    totals, limits, rounds = usage(c, t, now, labels, p)
    repeat = c.execute("""SELECT count(*) FROM tg_calls WHERE tenant=? AND user=?
        AND fingerprint=? AND at>? AND state NOT IN ('blocked','cached')""",
        (t,labels["user"],digest,now-60)).fetchone()[0] if digest else 0
    hard = []
    if p.loop_guard and insights.cycle(c,t,labels,digest):
        hard.append("任务循环")
    cap = next((r.calls_per_task for r in p.rules if r.enabled and r.scope=="agent"
                and r.name==labels['agent'] and r.calls_per_task),p.rounds)
    if rounds >= min(cap,p.rounds):
        hard.append("任务轮次")
    if p.duplicate_guard and repeat >= p.repeats:
        hard.append("重复请求")
    if size > p.context:
        hard.append("输入上下文")
    names = dict(DIMENSIONS, lifetime="全局累计", daily="全租户", minute="滚动分钟", task="单任务")
    remaining = {key:limits[key]-amount for key,amount in totals.items()}
    excess = [names[k]+"超额" for k,n in remaining.items() if n < size+output]
    warnings = [names[k]+"预警" for k,n in totals.items()
                if (n+size+output)*100 >= limits[k]*p.warning and remaining[k]>=size+output]
    decision = "allow"
    if p.task_warning and totals['task']+size+output >= p.task_warning:
        warnings.append("单任务高耗风险")
    reasons = hard + excess + warnings
    if reasons:
        decision = "alert"
    if (hard or excess) and p.action in ("block","degrade"):
        cap = min(remaining.values()) - size
        if p.action == "degrade" and not hard and cap > 0:
            output = min(output,cap)
            decision = "degrade"
        else:
            decision = "block"
    return decision, " · ".join(reasons), output


def insert(c, tenant, event, at, labels, p, source, state, **values):
    row = dict(tenant=tenant, event=event, at=at, revision=p.revision, source=source,
               state=state, **labels, **values)
    c.execute(f"INSERT INTO tg_calls ({','.join(row)}) VALUES ({','.join('?' for _ in row)})",
              tuple(row.values()))


class Blocked(Exception):
    pass


def number(value):
    return value if type(value) is int and 0 <= value <= 10**12 else None


def counts(raw, n):
    inp = number(raw.get("prompt_tokens",raw.get("input_tokens")))
    out = number(raw.get("completion_tokens",raw.get("output_tokens")))
    total = number(n)
    if inp is not None and out is not None:
        # Derive only an omitted total. Contradictory counters cannot safely
        # release a reservation or serve as a cache saving.
        if n is None:
            total = number(inp + out)
        if inp + out != total:
            return (None,) * 5
    if total is not None and any(x is not None and x > total for x in (inp, out)):
        return (None,) * 5
    if total is None:
        # A lone side of an unpriced request must not make the measured
        # breakdown larger than the sum of the settled calls.
        return (None,) * 5
    detail = raw.get("prompt_tokens_details") or {}
    read = number(detail.get("cached_tokens",raw.get("cache_read_input_tokens"))) if isinstance(detail,dict) else None
    write = number(raw.get("cache_creation_input_tokens"))
    if (read or 0) + (write or 0) > (inp if inp is not None else total - (out or 0)):
        # Keep valid billing counters, omit an impossible cache subset.
        read = write = None
    return inp,out,read,write,total


def anomalies(c,tenant,p,labels,total):
    flags=[]
    if p.spike_guard:
        if total >= p.spike:
            flags.append("单次高耗")
        baseline=c.execute("""SELECT avg(total),count(*) FROM
            (SELECT total FROM tg_calls WHERE tenant=? AND agent=? AND model=?
            AND state='ok' AND total>0 ORDER BY at DESC,rowid DESC LIMIT 20)""",
            (tenant,labels["agent"],labels["model"])).fetchone()
        if baseline[1]>=5 and total>=max(1000,baseline[0]*3):
            flags.append("用量突增")
    if p.task_warning:
        prior=c.execute("""SELECT coalesce(sum(total),0) FROM tg_calls
            WHERE tenant=? AND user=? AND task=?""",
            (tenant,labels["user"],labels["task"])).fetchone()[0]
        if prior+total>=p.task_warning:
            flags.append("单任务高耗")
    return flags


def persist(c,tenant,actor,p):
    p.revision+=1
    body=p.model_dump_json()
    c.execute("INSERT OR REPLACE INTO tg_policy VALUES(?,?)",(tenant,body))
    c.execute("INSERT INTO tg_versions VALUES(?,?,?,?,?)",(tenant,p.revision,time.time(),actor,body))


def hold(c,t,p,user,reason):
    if not p.auto_pause or user in p.paused or len(p.paused)>=1000:
        return
    p.paused.append(user)
    persist(c,t,"治理引擎",p)
    c.execute("INSERT INTO audit VALUES(?,?,?,?)",(t,"治理引擎","自动暂停 "+user+" · "+reason,time.time()))


class Meter:
    def __init__(self, db, tenant, user, agent, task):
        self.db, self.tenant = db, tenant
        self.user, self.agent, self.task = user, agent, task
        self.last = None
        self.failed_usage = 0
        self.cacheable = False
        with db() as c:
            self.p = policy(c,tenant)

    def labels(self, model):
        return identity(self.p,self.user,self.agent,self.task,model)

    def tool(self,kind,name,request,execute):
        # Atomically include in-flight invocations. Only MCP tools are restricted.
        event=uuid.uuid4().hex
        digest=fingerprint(name+"\0"+request)
        with self.db(True) as c:
            p=policy(c,self.tenant)
            start=time.time()
            reason=""
            if kind=="MCP":
                mt.before_call(c,self.tenant,self.user,self.task)
                if self.user in p.paused:
                    reason="成员已暂停"
                elif p.tool_guard:
                    if name in p.denied_tools:
                        reason="低价值工具禁用"
                    elif c.execute("""SELECT count(*) FROM tg_tools
                        WHERE tenant=? AND user=? AND kind='MCP' AND name=? AND digest=?
                        AND at>? AND state IN ('pending','ok')""",
                        (self.tenant,self.user,name,digest,start-60)).fetchone()[0]>=p.tool_repeats:
                        reason="低价值工具重复调用"
            c.execute("INSERT INTO tg_tools VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (self.tenant,event,start,self.user,self.agent,self.task,kind,name,digest,
                 "blocked" if reason else "pending",reason,len(request.encode()),0,0,p.revision))
        if reason:
            raise Blocked(reason)
        state,size="error",0
        try:
            result=execute()
            body=result if isinstance(result,str) else json.dumps(result,ensure_ascii=False,default=str)
            size=len(body.encode())
            state="ok"
            return result
        finally:
            with self.db(True) as c:
                c.execute("UPDATE tg_tools SET state=?,response_bytes=?,latency=? WHERE tenant=? AND id=?",
                    (state,size,int(1000*(time.time()-start)),self.tenant,event))

    def lookup(self, model, sid, key, personal):
        # Check policy and account for a hit in the same transaction. An ordinary
        # miss needs no write transaction and never reserves a second call.
        args = self.tenant, self.user, sid, key
        sql = """SELECT answer,tokens FROM cache WHERE t=? AND u=? AND sid=?
                 AND hash=? AND expires>?"""
        with self.db() as c:
            if not c.execute(sql, (*args,time.time())).fetchone():
                return None
        with self.db(True) as c:
            p = policy(c,self.tenant)
            if self.user in p.paused:
                raise Blocked("成员已暂停")
            if p.revision != self.p.revision:
                raise Blocked("缓存策略已更新，请重新提交任务")
            now = time.time()
            hit = c.execute(sql, (*args,now)).fetchone()
            if hit and (not isinstance(hit[0],str) or not hit[0].strip() or number(hit[1]) is None):
                return None
            if hit:
                mt.before_call(c,self.tenant,self.user,self.task)
                granted=mt.limits(c,self.tenant).models
                if granted is not None and model not in granted:
                    raise Blocked("租户未授权此模型")
                event = uuid.uuid4().hex
                insert(c,self.tenant,event,now,self.labels(model),p,
                       "local","cached",saved=hit[1],decision="cache",reason="")
                insights.record(c,self.tenant,event,dict(eligible=1, personal_hit=int(personal)))
            return hit

    def store(self, sid, key, answer, tokens):
        if not self.cacheable or tokens is None:
            return
        # An administrator may have revoked reuse while the gateway was busy.
        with self.db(True) as c:
            p = policy(c, self.tenant)
            if p.revision != self.p.revision or not p.cache_seconds:
                return
            c.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?,?,?,?,?)",
                      (self.tenant, self.user, sid, key, answer, tokens,
                       time.time() + p.cache_seconds))

    def invoke(self, gateway, model, prompt, send, trimmed=0, scope=False,
               request_key=None, can_cap=True, metrics=None, simple_chat=False):
        self.cacheable = False
        event = uuid.uuid4().hex
        digest = fingerprint(model+"\0"+(request_key or prompt))
        size = estimate(prompt) + (256 if scope else 0)
        with self.db(True) as c:
            p = policy(c,self.tenant)
            labels = identity(p,self.user,self.agent,self.task,model)
            start = time.time()
            cap = economy.ceiling(p,simple_chat)
            short_cap = cap < economy.ceiling(p)
            assignment=c.execute("select dept from mt_people where t=? and u=?",(self.tenant,self.user)).fetchone()
            if assignment and assignment[0]:
                labels["department"]=assignment[0]
            mt.before_call(c,self.tenant,self.user,self.task)
            ceilings=mt.limits(c,self.tenant)
            hard_cap=bool(ceilings.daily or ceilings.lifetime)
            decision,reason,cap = decide(c,self.tenant,start,labels,p,size,cap,digest)
            if decision == "degrade" and not can_cap:
                decision, reason = "block", reason + " · HTTP 目标不支持缩减输出"
            prompt_keys = ("optimize","context","retrieval","top_k","simple","complex",
                           "simple_window","focus_excerpt","dynamic","compress","rerank","routing","deduplicate")
            changed = any(getattr(p,key)!=getattr(self.p,key) for key in prompt_keys)
            reroute = metrics is not None and economy.ceiling(p,simple_chat) > economy.ceiling(self.p,simple_chat)
            if (reroute or (changed and (p.optimize or self.p.optimize))) and decision != "block":
                # The prompt was constructed under a different retrieval policy.
                decision, reason = "block", "上下文策略已更新，请重新提交任务"
            blocked = decision == "block"
            insert(c,self.tenant,event,start,labels,p,"local","blocked" if blocked else "pending",
                   decision=decision,reason=reason,reserved=0 if blocked else size+cap,
                   fingerprint=digest,trimmed=0 if blocked else trimmed)
            details=dict(metrics or {},prompt=len(prompt.encode()),short_cap=int(short_cap))
            insights.record(c,self.tenant,event,details)
            if blocked and ("超额" in reason or "任务循环" in reason or "任务轮次" in reason):
                hold(c,self.tenant,p,self.user,reason)
        sp = trace.get_current_span()
        sp.set_attribute("agentops.token.decision",decision)
        sp.set_attribute("agentops.token.revision",p.revision)
        if blocked:
            raise Blocked(reason)
        self.last = event
        raw = {}
        n = None
        failed = True
        finish = None
        try:
            settings = dict(gateway, _usage=raw, _cap=cap, _enforce=hard_cap or p.action!="observe" or p.optimize)
            answer,n = send(settings,model,prompt)
            if not isinstance(answer, str):
                raise ValueError("invalid model content")
            failed = False
            finish = settings.get("_finish_reason")
            self.cacheable = (p.revision == self.p.revision and decision != "degrade"
                              and (finish == "stop" or
                                   (finish is None and not (simple_chat and p.personal_cache)))
                              and bool(answer.strip()))
            return answer, counts(raw,raw.get("total_tokens",n))[-1]
        finally:
            inp,out,read,write,total = counts(raw,raw.get("total_tokens",n))
            if failed:
                self.failed_usage = total
            state = "error" if failed else "missing" if total is None else "ok"
            if total is not None:
                sp.set_attribute("agentops.tokens",total)
            # Never add estimates to measured totals. A successful response with
            # no usage consumes its original budget in quota windows only.
            held = size + cap if state == "missing" else 0
            with self.db(True) as c:
                reasons = [reason] if reason else []
                if not failed and finish == "length":
                    reasons.append("输出达到长度上限")
                    c.execute("""UPDATE tg_details SET metrics=json_set(metrics,'$.truncated',1)
                                 WHERE tenant=? AND event=?""",(self.tenant,event))
                if held:
                    reasons.append("缺少用量，按预留占额")
                if total is not None:
                    if total > size + cap:
                        reasons.append("超出预留")
                    reasons.extend(anomalies(c,self.tenant,p,labels,total))
                reason = " · ".join(reasons)
                c.execute("""UPDATE tg_calls SET state=?,total=?,input=?,output=?,cache_read=?,
                    cache_write=?,latency=?,reason=?,reserved=? WHERE tenant=? AND event=?""",
                    (state,total or 0,inp,out,read,write,int(1000*(time.time()-start)),reason,held,self.tenant,event))

    def judged(self, event, passed):
        with self.db(True) as c:
            c.execute("UPDATE tg_calls SET passed=? WHERE tenant=? AND event=?",
                      (int(passed),self.tenant,event))


def policy_audit(c,t):
    audit = []
    for row in c.execute("""SELECT revision,actor,at,body FROM tg_versions WHERE tenant=?
                          ORDER BY revision DESC LIMIT 51""",(t,)):
        audit.append(dict(row))
    defaults = Policy().model_dump()
    for i,row in enumerate(audit[:50]):
        before = json.loads(audit[i+1]["body"]) if i+1<len(audit) else {}
        row["changes"] = {k:v for k,v in json.loads(row["body"]).items()
                          if k!="revision" and v!=before.get(k,defaults.get(k))}
        del row["body"]
    return audit[:50]


def budget_snapshot(c,t,now,extended):
    day = midnight(now)
    today = dict(c.execute("""SELECT coalesce(sum(total) FILTER(WHERE at>=?),0) tokens,
        coalesce(sum(reserved) FILTER(WHERE state='pending' AND at>=?),0) pending,
        coalesce(sum(reserved) FILTER(WHERE state='missing' AND at>=?),0) estimated
        FROM tg_calls WHERE tenant=? AND at>=?""",
        (day,now-MAX_HOLD,day,t,min(day,now-MAX_HOLD))).fetchone())
    if extended:
        today["lifetime"]=c.execute("""SELECT coalesce(sum(total+reserved),0) FROM tg_calls
            WHERE tenant=? AND (state!='pending' OR at>=?)""",(t,now-MAX_HOLD)).fetchone()[0]
        today["minute"]=c.execute("""SELECT coalesce(sum(total+reserved),0) FROM tg_calls
            WHERE tenant=? AND at>=? AND (at>? OR state='pending')""",
            (t,now-MAX_HOLD,now-60)).fetchone()[0]
    today["forecast"] = round(today["tokens"] * DAY / max(1,now-day)) if now-day >= 3600 else None
    return today


def dashboard(c, t, days, group, view="full", task=""):
    now = time.time()
    start = midnight(now) - (days-1)*DAY
    if view != "alerts":
        p = policy(c,t)
        if view == "audit":
            return dict(now=now,policy=p,audit=policy_audit(c,t))
        if view == "quota":
            return dict(now=now,policy=p,today=budget_snapshot(c,t,now,True))
        if view == "incidents":
            return dict(now=now,policy=p,tool_events=insights.tool_events(c,t,start,task))
        if view == "status":
            return dict(now=now,policy=dict(action=p.action))
    where = """ FROM tg_calls g LEFT JOIN tariffs r ON r.t=g.tenant AND r.model=g.model
                WHERE g.tenant=? AND g.at>=? """
    args = (t,start)
    sums = """coalesce(sum(total),0) tokens, sum(input) input, sum(output) output,
         round(sum(g.total*r.rate)/1000000.0,6) cost,
         coalesce(sum(CASE WHEN r.rate IS NULL THEN g.total ELSE 0 END),0) unpriced,
         count(*) FILTER(WHERE source='history') historical,
         sum(cache_read) cache_read, sum(cache_write) cache_write,
         coalesce(sum(saved),0) saved, coalesce(sum(trimmed),0) trimmed,
         count(*) FILTER(WHERE state IN ('ok','missing','error')) calls,
         count(*) FILTER(WHERE state='blocked') blocked,
         count(*) FILTER(WHERE state='missing') missing,
         count(*) FILTER(WHERE reason!='' OR state IN ('missing','error','expired')) alerts,
         count(*) FILTER(WHERE state='error') errors,
         count(passed) judged, sum(passed) passed,
         sum(CASE WHEN state='ok' AND total>0 THEN passed END) valid_passed,
         sum(CASE WHEN passed IS NOT NULL AND state='ok' THEN total END) judged_tokens"""
    tools = dict(c.execute("""SELECT count(*) FILTER(WHERE state='error') tool_errors,
        count(*) FILTER(WHERE state='blocked') tool_blocked
        FROM tg_tools WHERE tenant=? AND at>=?""",args).fetchone())
    if view == "alerts":
        total = dict(c.execute("""SELECT count(*) FILTER(WHERE state='blocked') blocked,
            count(*) FILTER(WHERE state='missing') missing,
            count(*) FILTER(WHERE reason!='' OR state IN ('missing','error','expired')) alerts
            FROM tg_calls WHERE tenant=? AND at>=?""",args).fetchone())
        return dict(now=now,total={**total,**tools})
    total = dict(c.execute("SELECT "+sums+where,args).fetchone())
    total.update(tools)
    today = budget_snapshot(c,t,now,view=="full")
    period = 3600 if days == 1 else DAY
    chart_fields, chart_from, rank_fields = sums, where, sums
    if view == "monitor":
        chart_fields = "sum(total) tokens,sum(input) input,sum(output) output"
        chart_from = " FROM tg_calls WHERE tenant=? AND at>=? "
        rank_fields = """sum(total) tokens,round(sum(g.total*r.rate)/1000000.0,6) cost,
            count(*) FILTER(WHERE state IN ('ok','missing','error')) calls,
            count(*) FILTER(WHERE state='blocked') blocked"""
    series = [dict(r) for r in c.execute(
        f"SELECT cast((at-{start})/{period} as int) bucket, "+chart_fields+chart_from+" GROUP BY bucket",args)]
    # Only allow enumerated SQL identifiers.
    key = {"agent":"agent","model":"model","user":"user","department":"department",
           "project":"project","task":"task"}[group]
    rank = [dict(r) for r in c.execute(
        "SELECT g."+key+" name,"+rank_fields+where+" GROUP BY g."+key+" ORDER BY tokens DESC,name LIMIT 20",args)]
    if view == "monitor":
        # No bindings, suspension list or audit bodies in the 30-second poll.
        keys = {"action","daily","warning","revision",*DIMENSIONS,"task"}
        visible = p.model_dump(include=keys)
        # The strict policy writer must reject a read-only projection. Otherwise
        # omitted limits, suspensions and bindings silently revert to defaults.
        visible["partial"] = True
        visible["rules"] = [r.model_dump() for r in p.rules if r.scope == group and r.enabled]
        return dict(total=total,today=today,policy=visible,series=series,ranking=rank,now=now)
    return dict(total=total,today=today,policy=p,series=series,ranking=rank,
                audit=policy_audit(c,t),now=now)


def mount(app, db, auth, log, profiles):
    def admin(a=Depends(auth)):
        if not a[2]:
            raise HTTPException(403,"仅管理员可操作")
        return a[:2]

    @app.get("/api/governance/overview")
    def overview(days:int=Query(7,ge=1,le=31),
                 group:Literal["agent","model","user","department","project","task"]="agent",
                 view:Literal["full","monitor","quota","audit","incidents","alerts","status"]="full",
                 task:str=Query("",max_length=120),a=Depends(admin)):
        with db() as c:
            c.execute("BEGIN")
            return dashboard(c,a[0],days,group,view,task)

    @app.get("/api/governance/economy")
    def economy_stats(days:int=Query(7,ge=1,le=31),a=Depends(admin)):
        with db() as c:
            c.execute("BEGIN")
            now = time.time()
            stats = economy.summary(c,a[0],midnight(now)-(days-1)*DAY)
            return dict(now=now,policy=policy(c,a[0]),stats=stats)

    @app.get("/api/governance/analysis")
    def analysis(days:int=Query(7,ge=1,le=31),task:str=Query("",max_length=120),
                 panel:bool=False,a=Depends(admin)):
        with db() as c:
            c.execute("BEGIN")
            now = time.time()
            data = insights.analysis(c,a[0],midnight(now)-(days-1)*DAY,task,panel)
            if panel:
                data.update(now=now,policy=dict(action=policy(c,a[0]).action))
            return data

    @app.get("/api/governance/trends")
    def trends(a=Depends(admin)):
        with db() as c:
            return insights.periods(c,a[0],time.time())

    @app.get("/api/governance/turns")
    def conversation(days:int=Query(7,ge=1,le=31),offset:int=Query(0,ge=0),
                     session:str=Query("",max_length=120),a=Depends(admin)):
        with db() as c:
            return insights.turns(c,a[0],midnight(time.time())-(days-1)*DAY,session,offset)

    @app.get("/api/governance/events")
    def events(days:int=Query(7,ge=1,le=31), alerts:bool=False,
               offset:int=Query(0,ge=0),task:str=Query("",max_length=120),
               issue:Literal["","missing","failed","truncated"]="",a=Depends(admin)):
        now = time.time()
        where = "tenant=? AND at>=?"
        args = [a[0],midnight(now)-(days-1)*DAY]
        if issue:
            where += " AND source='local' AND " + {
                "missing": "state='missing'",
                "failed": "state IN ('error','expired')",
                "truncated": """state IN ('ok','missing') AND EXISTS (
                    SELECT 1 FROM tg_details d WHERE d.tenant=g.tenant AND d.event=g.event
                    AND json_extract(d.metrics,'$.truncated')=1)"""
            }[issue]
        if alerts:
            where += " AND (reason!='' OR state IN ('missing','error','expired'))"
        if task:
            where += " AND task=?"
            args.append(task)
        with db() as c:
            return [dict(row) for row in c.execute("""SELECT at,user,agent,department,project,model,
                task,source,total,input,output,cache_read,cache_write,latency,passed,saved,trimmed,
                decision,reason,revision,state,reserved,
                (SELECT sid FROM jobs WHERE t=g.tenant AND id=g.task AND g.source!='external') session,
                (SELECT round(rate*g.total/1000000.0,6) FROM tariffs WHERE t=g.tenant AND model=g.model) cost
                FROM tg_calls g WHERE """+where+
                " ORDER BY at DESC,rowid DESC LIMIT 51 OFFSET ?",(*args,offset))]

    @app.post("/api/governance/policy")
    def save(p:Policy,a=Depends(admin)):
        t,u = a
        models = profiles(t).get("gateway",{}).get("models",{})
        with db(True) as c:
            previous = policy(c,t)
            if previous.revision != p.revision:
                raise HTTPException(409,"策略已由其他管理员更新，请刷新后重试")
            # An older console may submit the complete pre-economy schema.
            # Omission must not reactivate a disabled cache or lift an output cap.
            for key in ("simple_output","personal_cache","cache_seconds","focus_excerpt"):
                if key not in p.model_fields_set:
                    setattr(p,key,getattr(previous,key))
            for name in (p.simple,p.complex):
                if name and name not in models:
                    raise HTTPException(422,"模型别名未配置")
            persist(c,t,u,p)
            log(c,t,u,f"Token 治理 v{p.revision} · {p.action}")
        return p

    @app.post("/api/governance/evaluate")
    def evaluate(e:Preview,a=Depends(admin)):
        with db() as c:
            c.execute("BEGIN")
            p = policy(c,a[0])
            labels = identity(p,e.user,e.agent,e.task,e.model)
            cap = min(economy.ceiling(p,e.simple_chat),e.output_budget)
            decision, reason, cap = decide(c,a[0],time.time(),labels,p,e.input_budget,cap,None)
            return dict(decision=decision,reason=reason,allowed=decision!="block",
                        output_budget=0 if decision=="block" else cap,revision=p.revision)

    @app.post("/api/telemetry/token")
    def ingest(e:Report,a=Depends(admin)):
        t,u = a
        event = "external:"+e.event_id
        digest = fingerprint(e.model_dump_json(exclude={"session","turn","tool"} if not (e.session or e.turn or e.tool) else set()))
        with db(True) as c:
            old = c.execute("SELECT fingerprint FROM tg_calls WHERE tenant=? AND event=?",(t,event)).fetchone()
            if old:
                if old[0]!=digest:
                    raise HTTPException(409,"事件 ID 已用于其他数据")
                return {"accepted":False,"duplicate":True}
            p = policy(c,t)
            labels = identity(p,e.user,e.agent,e.task,e.model,e.department,e.project)
            total = e.input_tokens+e.output_tokens
            now = time.time()
            _,reason,_ = decide(c,t,now,labels,p,e.input_tokens,e.output_tokens,None)
            flags=anomalies(c,t,p,labels,total)
            reason=" · ".join(([reason] if reason else [])+flags)
            insert(c,t,event,now,labels,p,"external",e.status,total=total,input=e.input_tokens,
                   output=e.output_tokens,cache_read=e.cache_read,cache_write=e.cache_write,
                   decision="report",reason=reason,latency=e.latency_ms,passed=e.passed,fingerprint=digest)
            insights.record(c,t,event,{},e.session,e.turn,e.tool)
            log(c,t,u,"Token 采集 "+e.event_id)
        return {"accepted":True,"duplicate":False}
