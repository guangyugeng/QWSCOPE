"""Tenant SOP revisions and daily scheduling on the existing SQLite job queue."""

import json
import os
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException
from night import day_key


def init(c):
    c.executescript("""
        create table if not exists sop_versions(
            t text, id text, rev integer, name text, body text, author text,
            stamp real, state text, primary key(t,id,rev));
        create table if not exists automation_runs(
            job text primary key, timer text, sop text, rev integer, name text, day text);
        create unique index if not exists one_daily_run on automation_runs(timer,day)
            where day is not null;
        create index if not exists timers_tenant on timers(t,u);
    """)
    columns = {r[1] for r in c.execute("pragma table_info(timers)")}
    for name, spec in {
        "enabled": "integer not null default 1",
        "sop": "text",
        "rev": "integer",
        "problem": "text",
    }.items():
        if name not in columns:
            c.execute(f"alter table timers add column {name} {spec}")


def check(ok, message, code=422):
    if not ok:
        raise HTTPException(code, message)


def normalize(text):
    check(isinstance(text, str) and len(text) <= 12000, "步骤合计不能超过 12000 字符")
    steps = [line.strip() for line in text.splitlines() if line.strip()]
    check(1 <= len(steps) <= 10, "请填写 1 至 10 个非空步骤，每行一步")
    return "\n".join(steps)


def validate_policy(b):
    for key, low, high in (
        ("start", 0, 23), ("end", 0, 23), ("load", 1, 100), ("limit", 1, 30)
    ):
        check(type(b.get(key)) is int and low <= b[key] <= high, "调度参数超出范围")
    check(b["start"] != b["end"], "起止时间不能相同")
    return {k: b[k] for k in ("start", "end", "load", "limit")}


def pressure():
    try:
        return os.getloadavg()[0] * 100 / max(os.cpu_count() or 1, 1)
    except (AttributeError, OSError):
        return None


def version(c, t, key, rev):
    check(isinstance(key, str) and type(rev) is int, "请选择 SOP 版本")
    row = c.execute(
        "select * from sop_versions where t=? and id=? and rev=?", (t, key, rev)
    ).fetchone()
    check(row, "无权访问或版本不存在", 403)
    return row


def published(row):
    check(row["state"] == "published", "SOP 版本未发布或已停用", 409)


def record(c, job, timer=None, sop=None, day=None):
    c.execute(
        "insert into automation_runs values(?,?,?,?,?,?)",
        (job, timer, sop["id"] if sop else None, sop["rev"] if sop else None,
         sop["name"] if sop else None, day),
    )


def dispatch(s, c, row, day=None):
    t, u = row["t"], row["u"]
    sop = None
    if row["sop"]:
        check(c.execute("select 1 from members where t=? and u=? and admin=1", (t, u)).fetchone(),
              "计划创建人已不具备管理员权限", 403)
        sop = version(c, t, row["sop"], row["rev"])
        published(sop)
    job = s.Job.model_validate_json(row["body"])
    if sop:
        job.kind, job.text = "SOP", sop["body"]
    job.nightly = day is not None
    key = s.submit(c, t, u, job)
    record(c, key, row["id"], sop, day)
    if day:
        c.execute("update timers set last=?,problem=null where id=?", (day, row["id"]))
    return key


def schedule(s, c, now, load):
    if load is None or not load >= 0:
        return
    policies = {}
    for r in c.execute("select * from timers where enabled=1").fetchall():
        t = r["t"]
        if t not in policies:
            policies[t] = s.cfg(c, t)[1]
        p = policies[t]
        day = day_key(now, p["start"], p["end"])
        if not day or load >= p["load"] or (r["last"] or "") >= day:
            continue
        try:
            dispatch(s, c, r, day)
            continue
        except HTTPException as exc:
            error = str(exc.detail)[:160]
        except ValueError:
            error = "计划数据无效，请重新创建"
        if r["problem"] != error:
            c.execute("update timers set problem=? where id=?", (error, r["id"]))
            s.log(c, t, r["u"], "夜间入队受阻 " + r["id"] + " " + error)


def register(s):
    @s.app.get("/api/automation/state")
    def state(a=Depends(s.auth)):
        t, _, admin = a
        s.require(admin)
        with s.db() as c:
            c.execute("begin")
            rev, p = s.cfg(c, t)
            now = datetime.now(timezone.utc)
            plans = []
            for row in c.execute("""
                select r.id,r.u,r.sid,r.enabled,r.last,r.sop,r.rev,r.problem,
                       v.name,v.state,
                       case when json_valid(r.body) then json_extract(r.body,'$.kind') end kind
                from timers r left join sop_versions v
                on v.t=r.t and v.id=r.sop and v.rev=r.rev
                where r.t=? order by r.rowid desc""", (t,)):
                plans.append(dict(row))
            return dict(
                rev=rev, policy=validate_policy(p), load=pressure(),
                clock=now.astimezone(ZoneInfo("Asia/Shanghai")).strftime("%m-%d %H:%M"),
                day=day_key(now, p["start"], p["end"]),
                versions=[dict(r) for r in c.execute(
                    "select * from sop_versions where t=? order by rowid desc", (t,)
                )],
                plans=plans,
                runs=[dict(r) for r in c.execute("""
                    select a.*,j.status,j.u,j.created,json_extract(j.body,'$.kind') kind
                    from jobs j join automation_runs a on a.job=j.id
                    where j.t=? order by j.created desc limit 100""", (t,))],
            )

    @s.app.post("/api/automation/{op}")
    def change(op: str, b: dict, a=Depends(s.auth)):
        t, u, admin = a
        s.require(admin)
        key, rev = b.get("id"), b.get("rev")
        check(key is None or isinstance(key, str), "无效标识")
        result = {}
        with s.db(True) as c:
            if op == "policy":
                current, policy = s.cfg(c, t)
                check(type(rev) is int and current == rev, "策略已更新，请刷新", 409)
                policy.update(validate_policy(b))
                c.execute("insert into configs values(?,?,?)", (t, current+1, s.dump(policy)))
                key = "v" + str(current+1)
            elif op == "save":
                name = b.get("name")
                check(isinstance(name, str) and 0 < len(name.strip()) <= 80, "名称应为 1 至 80 字")
                body = normalize(b.get("body"))
                if key:
                    version(c, t, key, rev)
                    latest = c.execute(
                        "select max(rev) from sop_versions where t=? and id=?", (t, key)
                    ).fetchone()[0]
                    check(latest == rev, "版本已更新，请刷新后编辑最新版本", 409)
                else:
                    key, rev = s.uid(), 0
                rev += 1
                c.execute("insert into sop_versions values(?,?,?,?,?,?,?,'draft')",
                          (t, key, rev, name.strip(), body, u, time.time()))
                result = dict(id=key, rev=rev)
            elif op in ("publish", "disable", "run", "plan"):
                row = version(c, t, key, rev)
                if op in ("publish", "disable"):
                    state = "published" if op == "publish" else "disabled"
                    check(row["state"] != state and
                          (op != "disable" or row["state"] == "published"),
                          "版本状态已变化，请刷新", 409)
                    c.execute("update sop_versions set state=? where t=? and id=? and rev=?",
                              (state, t, key, rev))
                    if op == "disable":
                        c.execute("update timers set enabled=0 where t=? and sop=? and rev=?",
                                  (t, key, rev))
                else:
                    published(row)
                    sid = b.get("sid")
                    s.require(isinstance(sid, str) and c.execute(
                        "select 1 from sessions where t=? and u=? and id=?", (t, u, sid)
                    ).fetchone())
                    job = s.Job(sid=sid, kind="SOP", text=row["body"], task="auto", nightly=op=="plan")
                    if op == "plan":
                        check(not c.execute(
                            "select 1 from timers where t=? and sid=? and sop=? and rev=?",
                            (t, sid, key, rev)).fetchone(), "此会话已存在该版本的计划", 409)
                        result["id"] = s.uid()
                        c.execute("insert into timers(id,t,u,sid,body,last,sop,rev) values(?,?,?,?,?,'',?,?)",
                                  (result["id"], t, u, sid, s.dump(job.model_dump()), key, rev))
                    else:
                        result["id"] = s.submit(c, t, u, job)
                        record(c, result["id"], sop=row)
            elif op in ("pause", "resume", "cancel", "trigger"):
                row = c.execute("select * from timers where t=? and id=?", (t, key)).fetchone()
                s.require(row)
                if op == "trigger":
                    s.require(row["u"] == u)
                    check(row["enabled"], "请先恢复计划", 409)
                    try:
                        result["id"] = dispatch(s, c, row)
                    except ValueError:
                        raise HTTPException(422, "计划数据无效，请重新创建")
                elif op == "cancel":
                    c.execute("delete from timers where t=? and id=?", (t, key))
                else:
                    if op == "resume" and row["sop"]:
                        published(version(c, t, row["sop"], row["rev"]))
                    c.execute("update timers set enabled=?,problem=null where t=? and id=?",
                              (int(op == "resume"), t, key))
            else:
                raise HTTPException(404)
            s.log(c, t, u, f"自动化 {op} {key} " + (f"v{rev} " if rev else "") + result.get("id", ""))
            return result
