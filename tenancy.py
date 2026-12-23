"""AgentOps directory and tenant context. Only the directory selects a database."""

import hashlib
import json
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field

shard = ContextVar("agentops_store", default="")
credential = ContextVar("agentops_credential", default=None)
permissions = (
    "model",
    "sandbox",
    "tool",
    "knowledge",
    "design",
    "evaluate",
    "schedule",
    "shared",
    "files",
)
groups = {
    "代码": "sandbox",
    "MCP": "tool",
    "检索": "knowledge",
    "ReMe": "knowledge",
    "评测": "evaluate",
    "OpenJudge": "evaluate",
    "批量评测": "evaluate",
    "提示词优化": "evaluate",
}
DIRECTORY = """
create table if not exists mt_roots(name text primary key,key text unique);
create table if not exists mt_tenants(
 t text primary key, label text, store text, state text default 'active',
 rev integer default 1, limits text default '{}', created real);
create table if not exists mt_people(
 t text,u text,key text unique,enabled integer default 1,dept text default '',
 role text default '',primary key(t,u));
create table if not exists mt_roles(t text,name text,grants text,primary key(t,name));
create table if not exists mt_depts(t text,name text,parent text,primary key(t,name));
create table if not exists mt_accounts(key text primary key, created real);
create table if not exists mt_links(account text,t text,u text,proof text unique,primary key(account,t));
create table if not exists mt_sessions(key text primary key,account text,proof text,expires real);
create index if not exists mt_session_time on mt_sessions(expires);
create table if not exists mt_shares(id text primary key,src text,dest text,actor text,
 name text,body text,state text,stamp real);
create index if not exists mt_incoming on mt_shares(dest,state);
create table if not exists mt_events(at real,actor text,action text,t text,detail text);
"""
LOCAL = """
create table if not exists mt_files(
 id text primary key,t text,u text,name text,stamp real,body blob);
create index if not exists mt_file_owner on mt_files(t,u);
create table if not exists mt_runs(job text primary key,share text);
create index if not exists mt_docs on docs(t,u);
create index if not exists mt_queue on jobs(t,status);
"""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class Limits(Strict):
    daily: int = Field(0, ge=0, le=10**13)
    lifetime: int = Field(0, ge=0, le=10**15)
    seats: int = Field(0, ge=0, le=1000000)
    storage: int = Field(0, ge=0, le=1000000)
    workers: int = Field(30, ge=1, le=30)
    slots: int = Field(3, ge=0, le=30)
    cpu: int = Field(1, ge=1, le=16)
    memory: int = Field(1, ge=1, le=64)
    sharing: bool = False
    pool: str = Field("", max_length=64)
    models: list[str] | None = Field(None, max_length=500)


class Provision(Strict):
    tenant: str
    label: str = Field("", max_length=80)
    owner: str
    limits: Limits = Field(default_factory=Limits)


class Change(Strict):
    tenant: str
    rev: int
    action: Literal["pause", "resume", "delete", "restore", "edit", "owner", "retire"]
    label: str = Field("", max_length=80)
    limits: Limits | None = None
    owner: str = ""
    confirm: str = ""


class Org(Strict):
    action: Literal[
        "department",
        "role",
        "assign",
        "disable",
        "enable",
        "remove_role",
        "remove_department",
        "reset",
    ]
    name: str
    parent: str = ""
    dept: str = ""
    role: str = ""
    grants: list[str] = Field(default_factory=list, max_length=16)


class Share(Strict):
    action: Literal["offer", "accept", "reject", "revoke", "run"]
    target: str = ""
    id: str = ""
    sid: str = ""
    text: str = Field("", max_length=6000)


class Link(Strict):
    action: Literal["add", "switch", "unlink", "rotate"]
    tenant: str = ""
    token: str = Field("", max_length=256)


def check(ok, msg="无权限或资源不可用", code=403):
    if not ok:
        raise HTTPException(code, msg)


def valid(x):
    check(
        re.fullmatch(r"[\w.-]{1,40}", x) and x not in (".", ".."),
        "名称限 1–40 个字母、汉字、数字、点、下划线或短横线",
        422,
    )
    return x


def key():
    return secrets.token_urlsafe(32)


def digest(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def bearer(req):
    h = req.headers.get("authorization", "")
    return digest(h[7:] if h.startswith("Bearer ") else "")


def event(c, actor, action, t="", detail=""):
    c.execute(
        "insert into mt_events values(?,?,?,?,?)",
        (time.time(), actor, action, t, detail),
    )


def rows(c, sql, *args):
    return [dict(x) for x in c.execute(sql, args)]


@contextmanager
def use(store):
    reset = shard.set(store)
    try:
        yield
    finally:
        shard.reset(reset)


def folder(db, store):
    if not re.fullmatch("[0-9a-f]{32}", store):
        raise ValueError("无效存储编号")
    return Path(str(db) + ".tenants") / store


def connect(db, create=False):
    store = shard.get()
    if not store:
        return sqlite3.connect(db, timeout=10)
    root = folder(db, store)
    path = root / "tenant.db"
    if create:
        root.mkdir(parents=True, mode=0o700, exist_ok=True)

    # Missing tenant media must never implicitly open an empty store.
    c = sqlite3.connect(
        path.resolve().as_uri() + ("?mode=rwc" if create else "?mode=rw"),
        uri=True,
        timeout=10,
    )
    c.execute("attach database ? as directory", (str(Path(db).resolve()),))
    return c


def initialize(c):
    c.executescript(LOCAL)
    if not shard.get():
        c.executescript(DIRECTORY)
        c.execute(
            """insert or ignore into mt_tenants(t,label,store,created)
                   select distinct t,t,'',? from members""",
            (time.time(),),
        )
        c.execute(
            "insert or ignore into mt_people(t,u,key) select t,u,key from members"
        )


def tenant(c, t, active=True):
    r = c.execute("select * from mt_tenants where t=?", (t,)).fetchone()
    check(r and (not active or r["state"] == "active"), "租户不存在或已停用")
    return r


def limits(c, t):
    return Limits.model_validate_json(tenant(c, t)["limits"])


def register_member(c, t, u, hashed):
    c.execute(
        "insert or ignore into mt_tenants(t,label,store,created) values(?,?,?,?)",
        (t, t, shard.get(), time.time()),
    )
    check(tenant(c, t)["store"] == shard.get())
    old = c.execute("select key from mt_people where t=? and u=?", (t, u)).fetchone()
    if old:
        c.execute("delete from mt_links where proof=?", old)
        c.execute("delete from mt_sessions where proof=?", old)
    else:
        cap = limits(c, t).seats
        check(
            not cap
            or c.execute("select count(*) from mt_people where t=?", (t,)).fetchone()[0]
            < cap,
            "成员名额已满",
            409,
        )
    c.execute(
        """insert into mt_people(t,u,key) values(?,?,?)
                 on conflict(t,u) do update set key=excluded.key""",
        (t, u, hashed),
    )


def root_key(c, name):
    secret = key()
    c.execute(
        "insert or replace into mt_roots values(?,?)", (valid(name), digest(secret))
    )
    event(c, name, "签发平台管理员令牌")
    return secret


def resolve(c, hashed, direct=False):
    if not direct:
        sess = c.execute(
            """select s.proof from mt_sessions s join mt_links l
                on s.proof=l.proof and s.account=l.account where s.key=? and expires>?""",
            (hashed, time.time()),
        ).fetchone()
        if sess:
            hashed = sess[0]
    p = c.execute("select * from mt_people where key=?", (hashed,)).fetchone()
    check(p, "令牌无效或会话过期", 401)
    check(p["enabled"], "成员已停用")
    return p, tenant(c, p["t"])


@contextmanager
def request_scope(store, hashed):
    marker = credential.set(hashed)
    try:
        with use(store):
            yield
    finally:
        credential.reset(marker)


def verify_write(c):
    # Revalidate a request after obtaining the writer lock. Workers have their own guard.
    if credential.get():
        p, r = resolve(c, credential.get())
        check(
            r["store"] == shard.get()
            and c.execute(
                "select 1 from members where t=? and u=? and key=?",
                (p["t"], p["u"], p["key"]),
            ).fetchone()
        )


def principal(s, hashed):
    with use(""), s.db() as c:
        p, r = resolve(c, hashed)
    with use(r["store"]), s.db() as c:
        row = c.execute(
            "select t,u,admin from members where key=? and t=? and u=?",
            (p["key"], p["t"], p["u"]),
        ).fetchone()
        check(row, "成员凭据已更换", 401)
        return tuple(row), r["store"]


def grants(c, t, u):
    r = c.execute(
        """select m.admin,p.enabled,p.role,r.grants from members m join mt_people p
      on p.key=m.key and p.t=m.t and p.u=m.u left join mt_roles r on p.t=r.t and r.name=p.role
      where m.t=? and m.u=?""",
        (t, u),
    ).fetchone()
    check(r and r["enabled"])
    check(tenant(c, t)["store"] == shard.get())
    if r["admin"] or not r["role"]:
        return list(permissions)
    return json.loads(r["grants"] or "[]")


def allow(c, t, u, *needs):
    check(set(needs) <= set(grants(c, t, u)), "当前角色未获此权限")


def job_guard(c, t, u, kind, nightly=False, share=None):
    needed = {groups.get(kind, "model")}
    if kind in ("批量评测", "提示词优化"):
        needed.add("model")
    if kind in ("模型", "AgentScope", "SOP"):
        needed.add("knowledge")
    if nightly:
        needed.add("schedule")
    if share:
        needed.add("shared")
        check(active_share(c, t, share), "共享授权已经撤销")
    allow(c, t, u, *needed)
    if kind == "代码":
        check(limits(c, t).slots, "租户沙箱已关闭")


def before_call(c, t, u, task):
    row = c.execute(
        """select j.body,r.share,j.status from jobs j left join mt_runs r on j.id=r.job
               where j.t=? and j.u=? and j.id=?""",
        (t, u, task),
    ).fetchone()
    if row:
        job = json.loads(row["body"])
        check(row["status"] == "running")
        job_guard(c, t, u, job["kind"], job.get("nightly"), row["share"])
        if c.execute("select 1 from office_jobs where job=?", (task,)).fetchone():
            allow(c, t, u, "files")


def content_right(kind):
    return {
        "评测集": "evaluate",
        "代码草稿": "sandbox",
        "记忆库": "knowledge",
        "知识库": "knowledge",
    }.get(kind, "design")


def content_guard(c, t, u, kind):
    if kind != "会话管理":
        allow(c, t, u, content_right(kind))


def profile(c, t, configured):
    q = limits(c, t)
    p = {k: v for k, v in configured.items() if not k.startswith("sandbox_")}
    if q.pool:
        p.pop("sandbox", None)
        if q.pool in configured and q.pool.startswith("sandbox_"):
            p["sandbox"] = configured[q.pool]
    if "sandbox" in p:
        p["sandbox"] = dict(p["sandbox"], cpu=q.cpu, memory=q.memory)
    if "gateway" in p and q.models is not None:
        p["gateway"] = dict(
            p["gateway"],
            models={
                k: v for k, v in p["gateway"].get("models", {}).items() if k in q.models
            },
        )
    return p


def validate_limits(s, t, q):
    p = s.raw_profiles(t)
    check(
        not q.pool or (q.pool.startswith("sandbox_") and q.pool in p),
        "未登记沙箱资源池",
        422,
    )
    check(
        q.models is None
        or set(q.models) <= set(p.get("gateway", {}).get("models", {})),
        "模型未登记",
        422,
    )


def doc_bytes(c, t):
    return c.execute(
        """select (select coalesce(sum(length(cast(body as blob))),0) from docs where t=?)
             +(select coalesce(sum(length(body)),0) from mt_files where t=?)
             +(select coalesce(sum(length(body)+coalesce(length(preview),0)+length(cast(meta as blob))),0)
               from office_revs join office_files on file=id where t=?)""",
        (t, t, t),
    ).fetchone()[0]


def storage_guard(c, t, body):
    storage_check(c, t, len(body if isinstance(body, bytes) else body.encode()))


def storage_check(c, t, size):
    cap = limits(c, t).storage
    if cap:
        check(
            doc_bytes(c, t) + size
            <= cap * 1048576,
            "租户文档存储已满",
            409,
        )


def usage(c, t, now):
    day = int((now + 28800) // 86400) * 86400 - 28800
    return dict(
        c.execute(
            """select coalesce(sum(total),0) tokens,coalesce(sum(reserved),0) held,
      coalesce(sum(case when at>=? then total else 0 end),0) today,
      coalesce(sum(case when at>=? or state='pending' then reserved else 0 end),0) pending
      from tg_calls where tenant=? and (state!='pending' or at>=?)""",
            (day, day, t, now - 1800),
        ).fetchone()
    )


def budget(c, t, now, model, amount):
    try:
        q = limits(c, t)
    except HTTPException:
        return "租户已停用", False
    if q.models is not None and model not in q.models:
        return "平台未授权该模型", True
    if not (q.daily or q.lifetime):
        return "", False
    n = usage(c, t, now)
    if q.daily and n["today"] + n["pending"] + amount > q.daily:
        return "平台日预算超额", True
    if q.lifetime and n["tokens"] + n["held"] + amount > q.lifetime:
        return "平台累计预算超额", True
    return "", True


def active_share(c, t, k):
    r = c.execute(
        """select * from mt_shares where dest=? and id=? and state='accepted'""", (t, k)
    ).fetchone()
    if not r:
        return None
    for x in (t, r["src"]):
        if not limits(c, x).sharing:
            return None
    return r


def summary(c, t):
    jobs = dict(
        c.execute(
            """select count(*) jobs,count(case when status='running' then 1 end) running,
        count(case when status='queued' then 1 end) queued,count(case when status='error' then 1 end) errors,
        count(case when status='running' and json_extract(body,'$.kind')='代码' then 1 end) boxes
        from jobs where t=?""",
            (t,),
        ).fetchone()
    )
    return dict(
        **jobs,
        **usage(c, t, time.time()),
        bytes=doc_bytes(c, t),
        members=c.execute("select count(*) from members where t=?", (t,)).fetchone()[0],
        admins=[
            a[0] for a in c.execute("select u from members where t=? and admin=1", (t,))
        ],
    )


def provision(s, item, actor):
    t = valid(item.tenant)
    validate_limits(s, t, item.limits)
    valid(item.owner)
    store = secrets.token_hex(16)
    with s.db() as c:
        check(
            not c.execute("select 1 from mt_tenants where t=?", (t,)).fetchone(),
            "租户标识已存在",
            409,
        )
    with use(store):
        s.init(create=True)
        with s.db(True) as c:
            check(
                not c.execute("select 1 from mt_tenants where t=?", (t,)).fetchone(),
                "租户标识已存在",
                409,
            )
            c.execute(
                "insert into mt_tenants(t,label,store,created,limits) values(?,?,?,?,?)",
                (t, item.label or t, store, time.time(), item.limits.model_dump_json()),
            )
            raw = s.issue(c, t, item.owner, True)
            event(c, actor, "创建租户", t, item.owner)
    return {"token": raw, "tenant": t}


def migrate(s, t):
    """Offline move from legacy shared SQLite. Always start with a fresh target."""
    with s.db() as c:
        r = tenant(c, t, False)
        check(
            not r["store"] and r["state"] == "paused", "仅可迁移已停用的共享库租户", 409
        )
    store = secrets.token_hex(16)
    with use(store):
        s.init(create=True)
        with s.db(True) as c:
            check(
                not tenant(c, t, False)["store"]
                and tenant(c, t, False)["state"] == "paused"
            )
            check(
                not c.execute(
                    "select 1 from directory.jobs where t=? and status='running'", (t,)
                ).fetchone(),
                "请先核对执行中的任务",
                409,
            )
            by_job = " in (select id from directory.jobs where t=?)"
            filters = {
                name: "t=?"
                for name in [
                    "members",
                    "configs",
                    "docs",
                    "sessions",
                    "timers",
                    "cache",
                    "audit",
                    "blueprints",
                    "tariffs",
                    "alerts_seen",
                    "mt_files",
                    "sop_versions",
                    "submission_receipts",
                    "sandbox_workspaces",
                ]
            }
            filters.update(
                {
                    name: "tenant=?"
                    for name in [
                        "tg_calls",
                        "tg_versions",
                        "tg_policy",
                        "tg_details",
                        "tg_tools",
                    ]
                }
            )
            filters.update({name: "id" + by_job for name in ("spans", "reviews")})
            filters.update(
                {
                    name: "job" + by_job
                    for name in ("launches", "assignments", "mt_runs")
                }
            )
            for name in ("automation_runs", "office_jobs", "sandbox_events", "model_usage"):
                filters[name] = "job" + by_job
            # Copy dependent rows while their source owners still exist.
            filters["office_revs"] = "file in (select id from directory.office_files where t=?)"
            filters["office_files"] = "t=?"
            filters["jobs"] = "t=?"
            for table, where in filters.items():
                cols = ",".join(
                    x[1] for x in c.execute(f"pragma main.table_info({table})")
                )
                count = c.execute(
                    f"insert into main.{table}({cols}) select {cols} from directory.{table} where {where}",
                    (t,),
                ).rowcount
                removed = c.execute(
                    f"delete from directory.{table} where {where}", (t,)
                ).rowcount
                check(count == removed, "迁移行数不一致", 409)
            check(c.execute("pragma main.integrity_check").fetchone()[0] == "ok")
            c.execute("update mt_tenants set store=?,rev=rev+1 where t=?", (store, t))
            event(c, "CLI", "迁移到独立库", t)


def manage(s, c, t, u, b):
    name = valid(b.name)
    if b.action in ("role", "department"):
        if b.action == "role":
            check(set(b.grants) <= set(permissions), "无效权限", 422)
            c.execute(
                "insert or replace into mt_roles values(?,?,?)",
                (t, name, json.dumps(sorted(set(b.grants)))),
            )
        else:
            seen = {name}
            node = b.parent
            while node:
                check(node not in seen, "部门层级存在循环", 409)
                seen.add(node)
                r = c.execute(
                    "select parent from mt_depts where t=? and name=?", (t, node)
                ).fetchone()
                check(r, "上级部门不存在", 422)
                node = r[0]
            c.execute(
                "insert or replace into mt_depts values(?,?,?)", (t, name, b.parent)
            )
    elif b.action.startswith("remove_"):
        field, table = (
            ("role", "mt_roles") if b.action == "remove_role" else ("dept", "mt_depts")
        )
        check(
            not c.execute(
                f"select 1 from mt_people where t=? and {field}=?", (t, name)
            ).fetchone(),
            "请先转移成员",
            409,
        )
        if field == "dept":
            check(
                not c.execute(
                    "select 1 from mt_depts where t=? and parent=?", (t, name)
                ).fetchone(),
                "请先转移下级部门",
                409,
            )
        check(
            c.execute(f"delete from {table} where t=? and name=?", (t, name)).rowcount
        )
    else:
        check(
            c.execute(
                "select 1 from members where t=? and u=? and admin=0", (t, name)
            ).fetchone()
        )
        if b.action == "assign":
            for val, table in [(b.dept, "mt_depts"), (b.role, "mt_roles")]:
                check(
                    not val
                    or c.execute(
                        f"select 1 from {table} where t=? and name=?", (t, val)
                    ).fetchone(),
                    "部门或角色不存在",
                    422,
                )
            c.execute(
                "update mt_people set dept=?,role=? where t=? and u=?",
                (b.dept, b.role, t, name),
            )
        elif b.action == "reset":
            return {"token": s.issue(c, t, name, False)}
        else:
            c.execute(
                "update mt_people set enabled=? where t=? and u=?",
                (int(b.action == "enable"), t, name),
            )
            if b.action == "disable":
                c.execute(
                    "update jobs set status='cancelled' where t=? and u=? and status='queued'",
                    (t, name),
                )
                s.issue(c, t, name, False)
            else:
                return {"token": s.issue(c, t, name, False)}
    return {}


def mount(s):
    app = s.app

    def root(req: Request):
        with s.db() as c:
            r = c.execute(
                "select name from mt_roots where key=?", (bearer(req),)
            ).fetchone()
            check(r, "请使用平台管理员令牌", 401)
            return r[0]

    @app.get("/account")
    @app.get("/platform")
    def platform():
        return FileResponse("static/platform.html")

    @app.get("/api/platform/overview")
    def overview(actor=Depends(root)):
        with s.db() as c:
            tenants = rows(c, "select * from mt_tenants order by created desc")
            audit = rows(c, "select * from mt_events order by rowid desc limit 150")
        for r in tenants:
            store = r.pop("store")
            r.update(
                independent=bool(store),
                limits=Limits.model_validate_json(r["limits"]).model_dump(),
            )
            try:
                with use(store), s.db() as c:
                    r.update(summary(c, r["t"]))
                p = s.raw_profiles(r["t"])
                r["pools"] = [k for k in p if k.startswith("sandbox_")]
                r.update(
                    catalog=list(p.get("gateway", {}).get("models", {})),
                    sandbox=bool(
                        p.get(r["limits"]["pool"] or "sandbox", {}).get("domain")
                    ),
                )
            except (sqlite3.Error, OSError, ValueError):
                r.update(unavailable=True)
        return dict(actor=actor, tenants=tenants, audit=audit)

    @app.post("/api/platform/create")
    def create(b: Provision, actor=Depends(root)):
        return provision(s, b, actor)

    @app.post("/api/platform/change")
    def change(b: Change, actor=Depends(root)):
        t = b.tenant
        with s.db() as c:
            store = tenant(c, t, False)["store"]
        with use(store), s.db(True) as c:
            r = tenant(c, t, False)
            check(r["rev"] == b.rev, "租户配置已更新，请刷新", 409)
            result = {}
            detail = ""
            if b.action == "edit":
                check(b.limits and r["state"] != "deleted", "需要完整配额", 422)
                validate_limits(s, t, b.limits)
                detail = b.limits.model_dump_json()
                c.execute(
                    "update mt_tenants set label=?,limits=? where t=?",
                    (b.label or r["label"], detail, t),
                )
                if not b.limits.sharing:
                    c.execute(
                        "update mt_shares set state='revoked' where (src=? or dest=?) and state in ('pending','accepted')",
                        (t, t),
                    )
            elif b.action == "retire":
                check(r["state"] == "active" and b.confirm == t, "请确认租户标识", 409)
                check(
                    c.execute(
                        "select 1 from members where t=? and u=? and admin=1",
                        (t, b.owner),
                    ).fetchone()
                )
                check(
                    c.execute(
                        "select count(*) from members where t=? and admin=1", (t,)
                    ).fetchone()[0]
                    > 1,
                    "请先添加另一名管理员",
                    409,
                )
                s.issue(c, t, b.owner, False)
                c.execute(
                    "update mt_people set enabled=0 where t=? and u=?", (t, b.owner)
                )
                c.execute(
                    "update jobs set status='cancelled' where t=? and u=? and status='queued'",
                    (t, b.owner),
                )
                detail = b.owner
            elif b.action == "owner":
                check(r["state"] == "active" and b.confirm == t, "请确认租户标识", 409)
                old = c.execute(
                    "select admin from members where t=? and u=?", (t, valid(b.owner))
                ).fetchone()
                check(not old or old[0], "普通用户不能直接提升，请用独立管理账号", 409)
                result["token"] = s.issue(c, t, b.owner, True)
                detail = b.owner
            else:
                before, after = {
                    "pause": ("active", "paused"),
                    "resume": ("paused", "active"),
                    "delete": ("paused", "deleted"),
                    "restore": ("deleted", "paused"),
                }[b.action]
                check(before == r["state"], "租户状态不允许此操作", 409)
                if after == "deleted":
                    check(b.confirm == t, "请输入租户标识确认删除", 422)
                    check(
                        not c.execute(
                            "select 1 from jobs where t=? and status='running'", (t,)
                        ).fetchone(),
                        "仍有任务运行",
                        409,
                    )
                    c.execute(
                        "update mt_shares set state='revoked' where src=? or dest=?",
                        (t, t),
                    )
                    c.execute("delete from mt_links where t=?", (t,))
                    for m in rows(c, "select u from members where t=?", t):
                        h = digest(key())
                        c.execute(
                            "update members set key=? where t=? and u=?", (h, t, m["u"])
                        )
                        c.execute(
                            "update mt_people set key=? where t=? and u=?",
                            (h, t, m["u"]),
                        )
                if after != "active":
                    c.execute(
                        "update jobs set status='cancelled' where t=? and status='queued'",
                        (t,),
                    )
                    c.execute(
                        "delete from mt_sessions where proof in (select key from mt_people where t=?)",
                        (t,),
                    )
                c.execute("update mt_tenants set state=? where t=?", (after, t))
            c.execute("update mt_tenants set rev=rev+1 where t=?", (t,))
            event(c, actor, b.action, t, detail)
            return result

    @app.get("/api/files/list")
    def files(a=Depends(s.auth)):
        t, u, _ = a
        with s.db() as c:
            allow(c, t, u, "files")
            return rows(
                c,
                "select id,name,stamp,length(body) size from mt_files where t=? and u=? order by stamp desc",
                t,
                u,
            )

    @app.post("/api/files/upload")
    async def upload(req: Request, name: str, a=Depends(s.auth)):
        from starlette.concurrency import run_in_threadpool

        t, u, _ = a
        check(
            0 < len(name.strip()) <= 160 and not re.search(r"[\\/\x00-\x1f]", name),
            "文件名无效",
            422,
        )
        content = bytearray()
        async for block in req.stream():
            check(len(content) + len(block) <= 16 * 1048576, "单文件上限 16 MiB", 413)
            content.extend(block)

        def save():
            with s.db(True) as c:
                allow(c, t, u, "files")
                blob = bytes(content)
                storage_guard(c, t, blob)
                k = s.uid()
                c.execute(
                    "insert into mt_files values(?,?,?,?,?,?)",
                    (k, t, u, name, time.time(), blob),
                )
                s.log(c, t, u, "上传文件 " + k)
                return {"id": k}

        return await run_in_threadpool(save)

    @app.get("/api/files/download/{k}")
    def download(k: str, a=Depends(s.auth)):
        t, u, _ = a
        with s.db() as c:
            allow(c, t, u, "files")
            r = c.execute(
                "select name,body from mt_files where t=? and u=? and id=?", (t, u, k)
            ).fetchone()
            check(r)
            return Response(
                r["body"],
                media_type="application/octet-stream",
                headers={
                    "Content-Disposition": "attachment; filename*=UTF-8''"
                    + quote(r["name"], safe=""),
                    "X-Content-Type-Options": "nosniff",
                },
            )

    @app.post("/api/files/remove/{k}")
    def remove(k: str, a=Depends(s.auth)):
        t, u, _ = a
        with s.db(True) as c:
            allow(c, t, u, "files")
            check(
                c.execute(
                    "delete from mt_files where t=? and u=? and id=?", (t, u, k)
                ).rowcount
            )
            s.log(c, t, u, "删除文件 " + k)
            return {}

    @app.get("/api/org/state")
    def org(a=Depends(s.auth)):
        t, _, admin = a
        check(admin)
        with s.db() as c:
            return dict(
                roles=[
                    dict(name=x[0], grants=json.loads(x[1]))
                    for x in c.execute(
                        "select name,grants from mt_roles where t=?", (t,)
                    )
                ],
                departments=rows(
                    c, "select name,parent from mt_depts where t=? order by name", t
                ),
                members=rows(
                    c,
                    """select m.u,m.admin,p.enabled,p.dept,p.role from members m join mt_people p
                  on m.key=p.key where m.t=? order by m.admin desc,m.u""",
                    t,
                ),
                limits=limits(c, t).model_dump(),
                stats=summary(c, t),
                independent=bool(shard.get()),
            )

    @app.post("/api/org/change")
    def org_change(b: Org, a=Depends(s.auth)):
        t, u, admin = a
        check(admin)
        with s.db(True) as c:
            s.log(
                c,
                t,
                u,
                "组织权限 "
                + b.action
                + " "
                + b.name
                + " "
                + b.dept
                + " "
                + b.role
                + " "
                + ",".join(b.grants),
            )
            return manage(s, c, t, u, b)

    @app.get("/api/shares/state")
    def shares(a=Depends(s.auth)):
        t, u, admin = a
        with s.db() as c:
            allow(c, t, u, "shared")
            enabled = limits(c, t).sharing
            incoming = (
                rows(
                    c,
                    """select s.id,s.src,s.name,s.state,s.stamp from mt_shares s
                join mt_tenants r on s.src=r.t where s.dest=? and r.state='active'
                and (s.state='accepted' or (? and s.state='pending'))""",
                    t,
                    admin,
                )
                if enabled
                else []
            )
            outgoing = (
                rows(
                    c,
                    "select id,name,dest,state,stamp from mt_shares where src=? order by stamp desc",
                    t,
                )
                if admin
                else []
            )
            return dict(enabled=enabled, incoming=incoming, outgoing=outgoing)

    @app.post("/api/shares/change")
    def share(b: Share, a=Depends(s.auth)):
        t, u, admin = a
        with s.db(True) as c:
            allow(c, t, u, "shared")
            check(limits(c, t).sharing, "平台未开启共享")
            check(admin or b.action == "run")
            k = b.id
            if b.action == "offer":
                check(t != b.target and limits(c, b.target).sharing)
                doc = c.execute(
                    "select name,body from docs where t=? and u=? and kind='智能体' and id=?",
                    (t, u, k),
                ).fetchone()
                check(
                    doc and len(doc[1]) <= 6000,
                    "请选择自己的智能体，指令限 6000 字",
                    422,
                )
                k = s.uid()
                c.execute(
                    "insert into mt_shares values(?,?,?,?,?,?,'pending',?)",
                    (k, t, b.target, u, *doc, time.time()),
                )
            elif b.action == "run":
                item = active_share(c, t, k)
                check(item)
                prompt = (item["body"] + "\n" + b.text).strip()
                check(0 < len(prompt) <= 12000, "输入过长或为空", 422)
                job = s.submit(c, t, u, s.Job(kind="模型", sid=b.sid, text=prompt))
                c.execute("insert into mt_runs values(?,?)", (job, k))
                s.log(c, t, u, "运行共享智能体 " + k)
                return {"id": job}
            elif b.action == "revoke":
                check(
                    c.execute(
                        """update mt_shares set state='revoked' where id=? and src=?
                      and state in ('pending','accepted')""",
                        (k, t),
                    ).rowcount
                )
            else:
                to = "accepted" if b.action == "accept" else "rejected"
                check(
                    c.execute(
                        "update mt_shares set state=? where dest=? and id=? and state='pending'",
                        (to, t, k),
                    ).rowcount
                )
            s.log(c, t, u, "共享 " + b.action + " " + k)
            event(c, t + "/" + u, "共享 " + b.action, t, k)
            return {"id": k}

    @app.post("/api/account/create")
    def new_account(req: Request):
        raw = key()
        with s.db(True) as c:
            p, _ = resolve(c, bearer(req), True)
            check(
                not c.execute(
                    "select 1 from mt_links where proof=?", (p["key"],)
                ).fetchone(),
                "成员已绑定，请使用原账号或重签成员令牌",
                409,
            )
            c.execute("insert into mt_accounts values(?,?)", (digest(raw), time.time()))
            c.execute(
                "insert into mt_links values(?,?,?,?)",
                (digest(raw), p["t"], p["u"], p["key"]),
            )
            event(c, p["u"], "创建多租户账号", p["t"])
        return {"account": raw}

    def account(req: Request):
        k = bearer(req)
        with s.db() as c:
            check(
                c.execute("select 1 from mt_accounts where key=?", (k,)).fetchone(),
                "账号令牌无效",
                401,
            )
        return k

    @app.get("/api/account/list")
    def memberships(ac=Depends(account)):
        with s.db() as c:
            return rows(
                c,
                """select l.t,l.u,r.label,r.state,p.enabled from mt_links l
                join mt_tenants r using(t) join mt_people p on p.key=l.proof where account=?""",
                ac,
            )

    @app.post("/api/account/change")
    def account_change(b: Link, ac=Depends(account)):
        with s.db(True) as c:
            check(c.execute("select 1 from mt_accounts where key=?", (ac,)).fetchone())
            c.execute("delete from mt_sessions where expires<=?", (time.time(),))
            if b.action == "rotate":
                new = key()
                c.execute("update mt_accounts set key=? where key=?", (digest(new), ac))
                c.execute(
                    "update mt_links set account=? where account=?", (digest(new), ac)
                )
                c.execute("delete from mt_sessions where account=?", (ac,))
                event(c, "账号持有人", "重签多租户令牌")
                return {"account": new}
            if b.action == "add":
                p, _ = resolve(c, digest(b.token), True)
                check(
                    c.execute(
                        "insert or ignore into mt_links values(?,?,?,?)",
                        (ac, p["t"], p["u"], p["key"]),
                    ).rowcount,
                    "该租户或成员已绑定",
                    409,
                )
                event(c, p["u"], "绑定账号", p["t"])
                return {}
            r = c.execute(
                "select * from mt_links where account=? and t=?", (ac, b.tenant)
            ).fetchone()
            check(r)
            event(c, r["u"], b.action, r["t"])
            c.execute(
                "delete from mt_sessions where account=? and proof=?", (ac, r["proof"])
            )
            if b.action == "unlink":
                c.execute(
                    "delete from mt_links where account=? and t=?", (ac, b.tenant)
                )
                return {}
            resolve(c, r["proof"], True)
            raw = key()
            c.execute(
                "insert into mt_sessions values(?,?,?,?)",
                (digest(raw), ac, r["proof"], time.time() + 28800),
            )
            return {"token": raw}
