"""Tenant-scoped control plane. Runtime work stays on the existing job queue."""
import json
import math
import tenancy as mt
import os
import time
from collections import defaultdict

from fastapi import Depends, HTTPException, Request
from pydantic import ValidationError

# Fields are also the UI form schema. A trailing '?' denotes an optional field.
SCHEMA = {
    "DeliveryAI": {"需求": "多行", "验收标准": "多行", "阶段": ["待规划", "开发中", "待验收", "已交付"], "产物?": "多行"},
    "Harness 配置": {"指令": "多行", "引擎": ["模型", "AgentScope", "检索", "ReMe"], "任务": ["auto","chat","plan","code","review"], "模型?": "@模型", "技能?": "@技能"},
    "智能体运行时": {"配置": "@Harness 配置", "并发上限": [1,30]},
    "沙箱模板库": {"语言": ["Python","Node.js","Java"], "依赖?": "文本", "示例代码": "多行"},
    "工具集": {"工具": "*工具"},
    "评测对象": {"指令": "多行", "模型?": "@模型", "HTTP 服务?": "@评测服务"},
    "数据中心": {"样本": "JSON"},
    "评估器中心": {"算法": ["exact_match","char_overlap","word_overlap","模型评分"], "评分标准?": "多行", "通过分数": [0,100]},
    "评估实验": {"对象": "@评测对象", "数据": "@数据中心", "评估器": "@评估器中心"},
    "场景评测": {"对象": "@评测对象", "数据": "@数据中心", "评估器": "@评估器中心"},
    "优化": {"对象": "@评测对象", "数据": "@数据中心", "评估器": "@评估器中心", "轮次": [1,3]},
    "用户池管理": {"成员": "*成员"},
    "凭据管理": {"绑定服务": "@服务"},
    "智能体身份管理": {"所有者": "@成员", "凭据?": "@凭据管理"},
    "策略管理": {"用户池": "@用户池管理", "身份?": "@智能体身份管理", "工具": "*工具"},
    "网关": {"服务": ["MCP","模型","沙箱"], "每分钟任务数": [1,10000], "状态": ["开放","关闭"]},
    "告警管理": {"范围": ["全部","智能体","工具"], "指标": ["错误率 %","P90 毫秒"], "阈值": [1,3600000], "级别": ["警告","严重","致命"]},
}
ADMIN = {"用户池管理","凭据管理","智能体身份管理","策略管理","网关","告警管理"}
EXPERIMENTS = {"评估实验", "场景评测", "优化"}
RUN = EXPERIMENTS | {"DeliveryAI","Harness 配置","智能体运行时","沙箱模板库","工具集"}
SERVICES = {"MCP":"MCP","代码":"沙箱", **{x:"模型" for x in (
    "模型","AgentScope","SOP","提示词优化","本地迭代","批量评测")}}
DDL = """
create table if not exists blueprints(
 id text, rev integer, t text, owner text, kind text, name text,
 spec text, active integer, stamp real, primary key(id,rev));
create index if not exists bp_scope on blueprints(t,owner,kind);
create view if not exists current_bp as select * from blueprints b where
 not exists(select 1 from blueprints v where v.id=b.id and v.rev>b.rev);
create table if not exists launches(
 job text primary key, resource text, rev integer, meta text);
create index if not exists launches_resource on launches(resource);
create table if not exists assignments(job text primary key, reviewer text, stamp real);
create table if not exists tariffs(t text, model text, rate real, primary key(t,model));
create table if not exists alerts_seen(t text, rule text, rev integer, stamp real, actor text,
 primary key(t,rule,rev));
create index if not exists console_time on jobs(t,created);
"""


def check(ok, message="参数无效", code=422):
    if not ok:
        raise HTTPException(code, message)


def resource(c, t, u, key, kind=None, active=True, rev=None):
    check(isinstance(key,str))
    sql = "select * from current_bp where id=? and t=? and owner=?"
    args = [key,t,u]
    if rev is not None:
        sql = "select * from blueprints where id=? and t=? and owner=? and rev=?"
        args.append(rev)
    r = c.execute(sql,args).fetchone()
    check(r and (not kind or r["kind"]==kind) and (not active or r["active"]),
          "资源不存在、已停用或无权访问",403)
    return {**dict(r),"spec":json.loads(r["spec"])}


def shared(c,t,kind):
    return [json.loads(x[0]) for x in c.execute(
        "select spec from current_bp where t=? and owner='' and kind=? and active=1",(t,kind))]


def credential(profile, service):
    # Never accept arbitrary environment names or return secret material.
    fields = [v for k,v in profile.get(service,{}).items() if k in ("idEnv","secretEnv","tokenEnv") and v]
    return "未引用" if not fields else ("已配置" if all(os.getenv(k) for k in fields) else "缺失")


def guard(c,t,u,kind,text,profile,enqueue):
    service = SERVICES.get(kind)
    if not service:
        return
    for rule in shared(c,t,"网关"):
        if rule["服务"] != service:
            continue
        check(rule["状态"]=="开放","此网关已关闭",403)
        if enqueue:
            count = sum(SERVICES.get(r[0])==service for r in c.execute(
                "select json_extract(body,'$.kind') from jobs where t=? and created>?",(t,time.time()-60)))
            check(count<rule["每分钟任务数"],"达到网关每分钟任务上限",429)
    if service != "MCP":
        return
    # Preserve deployment ACL on legacy tenants. Once policy management is enabled,
    # disabling the last policy must NOT reopen access.
    if not c.execute("select 1 from blueprints where t=? and kind='策略管理'",(t,)).fetchone():
        return
    try:
        tool = json.loads(text)["name"]
    except (ValueError,KeyError,TypeError):
        raise HTTPException(422,"工具请求无效")
    for rule in shared(c,t,"策略管理"):
        if tool not in rule["工具"]:
            continue
        try:
            if u not in resource(c,t,"",rule["用户池"],"用户池管理")["spec"]["成员"]:
                continue
            if rule.get("身份"):
                ident=resource(c,t,"",rule["身份"],"智能体身份管理")["spec"]
                if ident["所有者"]!=u:
                    continue
                if ident.get("凭据"):
                    service=resource(c,t,"",ident["凭据"],"凭据管理")["spec"]["绑定服务"]
                    if service!="MCP" or credential(profile,service)!="已配置":
                        continue
            if tool in profile.get("MCP",{}).get("allowed",[]):
                return
        except HTTPException:
            continue
    raise HTTPException(403,"无匹配的 MCP 授权")


def catalog(c,t,u,p,admin):
    result={"评测服务":[x for x in p if x.startswith("eval_")],
            "技能":[r[0] for r in c.execute("select name from docs where t=? and u=? and kind='技能'",(t,u))],
            "模型":list(p.get("gateway",{}).get("models",{})),
            "工具":p.get("MCP",{}).get("allowed",[])}
    if admin:
        result["成员"]=[r[0] for r in c.execute("select u from members where t=?",(t,))]
        result["服务"]=[x for x in ("gateway","MCP","RSI","sandbox") if x in p]
    return result


def validate(c,t,u,kind,spec,choices):
    check(isinstance(spec,dict) and set(spec)<=set(k.rstrip("?") for k in SCHEMA[kind]))
    clean={}
    for key,typ in SCHEMA[kind].items():
        field=key.rstrip("?")
        v=spec.get(field)
        if key.endswith("?") and v in ("",None):
            continue
        if isinstance(typ,list):
            if isinstance(typ[0],int):
                check(type(v)==int and typ[0]<=v<=typ[1],field+" 超出范围")
            else:
                check(v in typ,field+" 选项无效")
        elif typ=="JSON":
            check(isinstance(v,list) and 1<=len(v)<=6 and
                  all(isinstance(x,dict) and set(x)=={"input","expected"} and
                      all(isinstance(y,str) and y.strip() for y in x.values()) for x in v)
                  and len(json.dumps(v,ensure_ascii=False))<=2000,
                  "需要 1–6 条 input / expected 样本，总长度不超过 2000 字符")
        elif typ.startswith("*"):
            check(isinstance(v,list) and 0<len(v)<=500 and all(x in choices[typ[1:]] for x in v),field+" 选择无效")
        elif typ.startswith("@"):
            target=typ[1:]
            if target in choices:
                check(v in choices[target],field+" 未配置")
            else:
                resource(c,t,u,v,target)
        else:
            check(isinstance(v,str) and v.strip() and len(v)<=(500 if typ=="文本" else 10000),field+" 缺失或过长")
        clean[field]=v
    if kind=="评测对象":
        check(not (clean.get("模型") and clean.get("HTTP 服务")),"模型和 HTTP 服务只能选择一个")
    if kind=="评估器中心" and clean["算法"]=="模型评分":
        check(clean.get("评分标准"),"模型评分需要评分标准")
    if kind=="告警管理" and clean["指标"]=="错误率 %":
        check(clean["阈值"]<=100)
    if kind=="DeliveryAI" and clean["阶段"]=="已交付":
        check(clean.get("产物"),"交付前需填写产物")
    return clean


def stats(rows):
    done=[x for x in rows if x["status"] in ("done","error","unknown")]
    ms=sorted(max(0,round((r["updated"]-r["created"])*1000)) for r in done)
    return {"任务数":len(rows),"已结束":len(done),
            "错误率 %":round(100*sum(x["status"]!="done" for x in done)/len(done),2) if done else 0,
            "P90 毫秒":ms[math.ceil(len(ms)*.9)-1] if ms else 0,
            "Token":sum(x["used"] or 0 for x in done),
            "缺失用量":sum(x["used"] is None for x in done)}


def overview(c,t,u,admin,hours):
    start=time.time()-hours*3600
    rows=c.execute("""select id,u,status,created,updated,used,model,json_extract(body,'$.kind') kind
      from jobs where t=? and (u=? or ?) and created>=? order by created desc""",(t,u,admin,start)).fetchall()
    rates=dict(c.execute("select model,rate from tariffs where t=?",(t,)))
    groups=defaultdict(list)
    # Keep member observations unchanged. In the admin bill, split completed
    # multi-model jobs by their measured calls. No external reports or double billing.
    usage = defaultdict(list)
    if admin:
        for item in c.execute("""select g.task, g.model, sum(g.total) tokens,
                         max(g.state='missing') missing
                  from tg_calls g join jobs j on g.tenant=j.t and g.task=j.id
                  where g.tenant=? and g.source='local' and j.created>=?
                    and j.status in ('done','error','unknown')
                    and g.state in ('ok','missing','error','cached')
                  group by g.task, g.model""", (t,start)):
            usage[item["task"]].append(item)
    for row in rows:
        if row["id"] in usage:
            for call in usage[row["id"]]:
                groups[call["model"],row["kind"]].append(
                    dict(row, used=call["tokens"] if call["tokens"] or not call["missing"] else None)
                )
        else:
            groups[row["model"] or "未分配",row["kind"]].append(row)
    costs=[]
    for (model,kind),items in groups.items():
        s=stats(items)
        costs.append(dict(model=model,kind=kind,rate=rates.get(model),
                          amount=round(s["Token"]*rates[model]/1e6,6) if model in rates else None,**s))
    alerts=[]
    if admin:
        for rule in c.execute("""select b.*,a.stamp ack,a.actor from current_bp b left join alerts_seen a
          on b.t=a.t and b.id=a.rule and b.rev=a.rev where b.t=? and b.kind='告警管理' and active=1""",(t,)):
            spec=json.loads(rule["spec"])
            scope=spec["范围"]
            items=[r for r in rows if scope=="全部" or (r["kind"]=="MCP")== (scope=="工具")]
            summary=stats(items)
            value=summary[spec["指标"]]
            if value>=spec["阈值"]:
                latest=max(r["updated"] for r in items if r["status"] in ("done","error","unknown"))
                alerts.append(dict(id=rule["id"],name=rule["name"],value=value,**spec,
                                   ack=rule["actor"] if (rule["ack"] or 0)>=latest else ""))
    return dict(summary=stats(rows),alerts=alerts,costs=costs,rates=rates,recent=[dict(x) for x in rows[:100]])


def launch(s,c,t,u,admin,b,p):
    item=resource(c,t,u,b.get("id"))
    kind=item["kind"]
    check(kind in RUN)
    spec=item["spec"]
    meta={"name":item["name"],"kind":kind}
    text=b.get("text","")
    check(isinstance(text,str) and len(text)<=12000)
    args=dict(sid=b.get("sid"),text=text)
    if kind=="智能体运行时":
        n=c.execute("""select count(*) from launches l join jobs j on j.id=l.job
            where l.resource=? and j.status in ('queued','running')""",(item["id"],)).fetchone()[0]
        check(n<spec["并发上限"],"运行时并发已满",429)
        resource(c,t,u,spec["配置"],"Harness 配置")
        config=resource(c,t,u,spec["配置"],"Harness 配置",rev=spec["配置版本"])
        spec=config["spec"]
        meta["configRev"]=config["rev"]
    if kind in ("智能体运行时","Harness 配置"):
        if spec.get("技能"):
            check(spec["技能"] in catalog(c,t,u,p,False)["技能"],"技能已移除，请更新配置")
        args.update(kind=spec["引擎"],task=spec["任务"],skill=spec.get("技能",""),
                    text=spec["指令"]+"\n"+text)
        meta["model"]=spec.get("模型")
    elif kind=="沙箱模板库":
        args.update(kind="代码",lang=spec["语言"],deps=spec.get("依赖",""),text=text or spec["示例代码"])
    elif kind=="工具集":
        check(b.get("tool") in spec["工具"] and isinstance(b.get("arguments"),dict))
        args.update(kind="MCP",text=s.dump(dict(name=b["tool"],arguments=b["arguments"])))
    elif kind=="DeliveryAI":
        args.update(kind="模型",task="plan",text="拟定实施计划与验收步骤\n"+spec["需求"]+"\n"+spec["验收标准"]+"\n"+text)
    else:
        obj,ds,ev=[resource(c,t,u,spec[field],target) for field,target in
                   zip(("对象","数据","评估器"),("评测对象","数据中心","评估器中心"))]
        samples=ds["spec"]["样本"]
        check(kind!="优化" or len(samples)>=2,"优化至少需要两条样本")
        meta.update(endpoint=obj["spec"].get("HTTP 服务"), rubric=ev["spec"].get("评分标准",""), model=obj["spec"].get("模型"),threshold=ev["spec"]["通过分数"],
                    dataset=ds["id"],datasetRev=ds["rev"],grader=ev["id"],graderRev=ev["rev"],objectRev=obj["rev"])
        args.update(kind=("本地迭代" if admin else "提示词优化") if kind=="优化" else "批量评测",
                    rounds=spec.get("轮次",1),text=obj["spec"]["指令"],expected=s.dump(samples),method=ev["spec"]["算法"])
    try:
        job=s.Job(**args)
    except ValidationError:
        raise HTTPException(422,"会话或输入无效，合并后最多 12000 字符")
    mt.allow(c,t,u,"evaluate" if item["kind"] in EXPERIMENTS else "design")
    k=s.submit(c,t,u,job)
    c.execute("insert into launches values(?,?,?,?)",(k,item["id"],item["rev"],s.dump(meta)))
    return {"id":k}


def operation(kind):
    return "evaluate" if kind in EXPERIMENTS or kind in ("评测对象","数据中心","评估器中心") else "design"


def register(s):
    @s.app.get("/api/console/state")
    def state(hours:int=24,a=Depends(s.auth)):
        t,u,admin=a
        check(hours in (1,24,168,720))
        p=s.profiles(t)
        with s.db() as c:
            rights=mt.grants(c,t,u)
            choices=catalog(c,t,u,p,admin)
            if "design" not in rights:
                choices["技能"]=[]
            records=[]
            for r in c.execute("""select * from current_bp where t=? and
                    (owner=? or (owner='' and ?)) order by stamp desc""",(t,u,admin)):
                if operation(r["kind"]) not in rights:
                    continue
                spec=json.loads(r["spec"])
                status=credential(p,spec["绑定服务"]) if r["kind"]=="凭据管理" else ""
                records.append({**dict(r),"spec":spec,"binding":status})
            runs=[]
            for r in c.execute("""select j.id,j.u,j.status,j.created,j.used,j.model,j.output,l.*,
                  a.reviewer,(select verdict from reviews where id=j.id order by at desc limit 1) verdict
                  from launches l join jobs j on j.id=l.job left join assignments a on a.job=j.id
                  where j.t=? and (j.u=? or ?) order by j.created desc limit 200""",(t,u,admin)):
                d=dict(r)
                metadata=json.loads(d.pop("meta"))
                metadata["requestedModel"]=metadata.pop("model",None)
                d.update(metadata)
                raw=d.pop("output")
                if d["status"]=="done" and d["kind"] in EXPERIMENTS:
                    result=json.loads(raw)
                    scores=result.get("experiment",result)
                    d.update(passed=scores["passed"],total=scores["total"],improved=result.get("improved"))
                runs.append(d)
            for r in runs:
                r.pop("rubric",None)
            return dict(schema={k:v for k,v in SCHEMA.items() if admin or k not in ADMIN},
                        records=records,runs=runs,choices=choices,
                        reviewers=[r[0] for r in c.execute("select u from members where t=? and admin=1",(t,))] if admin else [],
                        **overview(c,t,u,admin,hours))

    @s.app.post("/api/runtime/{key}/invoke")
    def invoke(key:str,b:dict,request:Request,a=Depends(s.auth)):
        t,u,admin=a
        with s.db(True) as c:
            def create():
                resource(c,t,u,key,"智能体运行时")
                s.log(c,t,u,"调用运行时 "+key)
                return launch(s,c,t,u,admin,dict(b,id=key),s.profiles(t))
            return s.submit_once(c,t,u,request,b,create)

    @s.app.get("/api/console/history/{key}")
    def history(key:str,a=Depends(s.auth)):
        t,u,admin=a
        with s.db() as c:
            kind=c.execute("select kind from current_bp where id=? and t=? and (owner=? or (owner='' and ?))",(key,t,u,admin)).fetchone()
            if kind:
                mt.allow(c,t,u,operation(kind[0]))
            return [dict(r) for r in c.execute("""select rev,name,active,spec,stamp from blueprints
                where id=? and t=? and (owner=? or (owner='' and ?)) order by rev desc""",(key,t,u,admin))]

    @s.app.post("/api/console/{op}")
    def change(op:str,b:dict,request:Request,a=Depends(s.auth)):
        t,u,admin=a
        p=s.profiles(t)
        with s.db(True) as c:
            key=b.get("id","")
            check(isinstance(key,str) and len(key)<=64)
            now=time.time()
            if op=="launch":
                def create():
                    s.log(c,t,u,"控制台 launch")
                    return launch(s,c,t,u,admin,b,p)
                return s.submit_once(c,t,u,request,b,create)
            s.log(c,t,u,"控制台 "+op)
            if op=="assign":
                s.require(admin)
                reviewer=b.get("reviewer")
                check(isinstance(reviewer,str) and c.execute(
                    "select 1 from members where t=? and u=? and admin=1",(t,reviewer)).fetchone())
                s.require(c.execute("""select 1 from jobs j join launches l on j.id=l.job
                 where j.t=? and j.id=? and j.status='done'""",(t,key)).fetchone())
                check(not c.execute("select 1 from reviews where id=?",(key,)).fetchone(),"已完成评审",409)
                c.execute("insert or replace into assignments values(?,?,?)",(key,reviewer,now))
                return {}
            if op=="rate":
                s.require(admin)
                rate=b.get("rate")
                check(type(rate) in (int,float) and 0<=rate<=1e9 and isinstance(b.get("model"),str)
                      and b["model"] in p.get("gateway",{}).get("models",{}))
                c.execute("insert or replace into tariffs values(?,?,?)",(t,b["model"],rate))
                return {}
            if op=="ack":
                s.require(admin)
                r=resource(c,t,"",key,"告警管理")
                c.execute("insert or replace into alerts_seen values(?,?,?,?,?)",(t,key,r["rev"],now,u))
                return {}
            if op=="import":
                kind=b.get("kind")
                check(kind in ("知识库","记忆库","技能","评测集","智能体","会话管理"))
                rows=b.get("items")
                check(isinstance(rows,list) and 1<=len(rows)<=100,"每次导入 1–100 条")
                for row in rows:
                    check(isinstance(row,dict) and isinstance(row.get("name"),str) and 0<len(row["name"].strip())<=80)
                    if kind=="会话管理":
                        c.execute("insert into sessions values(?,?,?,?,?)",(s.uid(),t,u,s.cfg(c,t)[0],row["name"]))
                    else:
                        check(isinstance(row.get("body"),str) and 0<len(row["body"].strip())<=30000)
                        mt.content_guard(c,t,u,kind)
                        mt.storage_guard(c,t,row["body"])
                        c.execute("insert into docs values(?,?,?,?,?,?)",(s.uid(),t,u,kind,row["name"],row["body"]))
                return {"count":len(rows)}
            check(op in ("save","toggle","rollback"),"不支持的操作",404)
            kind=b.get("kind")
            check(isinstance(kind,str) and kind in SCHEMA)
            s.require(admin or kind not in ADMIN)
            mt.allow(c,t,u,operation(kind))
            owner="" if kind in ADMIN else u
            prev=resource(c,t,owner,key,kind,False) if key else None
            rev=prev["rev"] if prev else 0
            check(b.get("rev",0)==rev,"版本已变化，请刷新",409)
            active=prev["active"] if prev else 1
            if op=="save":
                name=b.get("name")
                spec=b.get("spec")
            else:
                check(prev)
                old=prev
                if op=="toggle":
                    active=1-active
                else:
                    check(type(b.get("target"))==int and 1<=b["target"]<rev)
                    old=resource(c,t,owner,key,kind,False,b["target"])
                name,spec=old["name"],old["spec"]
                if kind=="智能体运行时":
                    pinned=spec.pop("配置版本")
            check(isinstance(name,str) and 0<len(name.strip())<=80,"名称需为 1–80 字符")
            check(not c.execute("select 1 from current_bp where t=? and owner=? and kind=? and name=? and id<>?",
                         (t,owner,kind,name.strip(),key)).fetchone(),"已存在同名资源",409)
            if op=="toggle" and not active:
                spec=prev["spec"]
            else:
                spec=validate(c,t,owner,kind,spec,catalog(c,t,u,p,admin))
                if kind=="优化" and not admin:
                    spec["轮次"]=1
                if kind=="智能体运行时":
                    spec["配置版本"]=(resource(c,t,u,spec["配置"])["rev"] if op=="save" else
                                      pinned)
                if kind=="网关":
                    check(not c.execute("""select 1 from current_bp where t=? and kind='网关'
                         and id<>? and json_extract(spec,'$.服务')=?""",(t,key,spec["服务"])).fetchone(),
                         "该服务已有网关，请编辑原配置",409)
            key=key or s.uid()
            c.execute("insert into blueprints values(?,?,?,?,?,?,?,?,?)",
                      (key,rev+1,t,owner,kind,name.strip(),s.dump(spec),active,now))
            s.log(c,t,u,kind+" "+key+" v"+str(rev+1))
            return dict(id=key,rev=rev+1)
