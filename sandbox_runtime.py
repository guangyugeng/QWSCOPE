"""Single-process AgentOps bridge for AgentScope 2.0.13 and OpenSandbox 1.3.1.

One event loop owns every SDK handle. The database stores only bindings and
cleanup intents, never credentials, commands, or serialized SDK objects.
"""
import asyncio
import hashlib
import json
import logging
import sqlite3
import tenancy as mt
import os
import secrets
import ssl
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit
from weakref import WeakValueDictionary

import httpx
from agentscope.app.workspace_manager import IsolationPolicy, OpenSandboxWorkspaceManager
from agentscope.workspace import OpenSandboxWorkspace
from opensandbox import SandboxManager
from opensandbox.config import ConnectionConfig
from opensandbox.models.execd import ExecutionHandlers, RunCommandOpts
from opensandbox.models.sandboxes import NetworkPolicy, NetworkRule, SandboxFilter

from offline import endpoint

LOG = logging.getLogger(__name__)
META = "agentscope.workspace.id"
COMMAND_SECONDS = 180
DDL = """
create table if not exists sandbox_workspaces(
 wid text primary key, binding text not null, t text, u text, sid text, lang text,
 domain text, state text, last_use real, expires real, due real, retries integer,
 job text, remote text);
create unique index if not exists sandbox_live on sandbox_workspaces(binding)
 where state != 'purge';
create index if not exists sandbox_due on sandbox_workspaces(state,due);
create table if not exists sandbox_events(job text primary key, mode text);
"""


def digest(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def settings(cfg):
    idle = cfg.get("idleSeconds", 90)
    retain = cfg.get("retentionSeconds", 1800)
    limit = cfg.get("maxWorkspaces", 30)
    if not all(type(v) is int for v in (idle, retain, limit)) or not (
        10 <= idle <= 180 and idle < retain <= 86400 and 1 <= limit <= 1000
    ):
        raise ValueError("invalid sandbox lifecycle settings")
    domain = cfg["domain"]
    endpoint("https://" + domain)
    if "/" in domain or not os.environ.get(cfg["tokenEnv"], "").strip():
        raise ValueError("invalid sandbox endpoint or credential")
    return idle, retain, limit


def fingerprint(cfg):
    # In-memory only. Rotate the TLS transport when credentials/CA change.
    ca = Path(cfg["ca"]).stat().st_mtime_ns if cfg.get("ca") else None
    return digest(cfg, ca, os.environ[cfg["tokenEnv"]])


def connection(cfg):
    return ConnectionConfig(
        domain=cfg["domain"], protocol="https", api_key=os.environ[cfg["tokenEnv"]],
        request_timeout=timedelta(seconds=200), use_server_proxy=True,
        disable_metrics=True, enable_tracing=False, follow_redirects=False,
        transport=httpx.AsyncHTTPTransport(
            verify=ssl.create_default_context(cafile=cfg.get("ca")), trust_env=False
        ),
    )


class CodeWorkspace(OpenSandboxWorkspace):
    """Use the official provider without bootstrapping a networked MCP gateway."""

    def _connection_config(self):
        return self.connection

    async def initialize(self):
        if not self.is_alive:
            await self._provision_backend()
            self.is_alive = True

    async def _find_existing_sandbox(self):
        info = await super()._find_existing_sandbox()
        if info is not None:
            if (info.metadata or {}).get(META) != self.workspace_id:
                raise PermissionError("unexpected workspace metadata")
            if info.image and info.image.image != self.image:
                raise PermissionError("unexpected workspace image")
        return info

    async def _teardown_backend(self):
        # The stock provider logs and suppresses pause errors. Record them
        # durably so a failed pause cannot silently leave a running sandbox.
        async with self._renew_lock:
            box, self._sandbox = self._sandbox, None
            if box is None:
                return
            try:
                if not self._lease_lost:
                    async with asyncio.timeout(12):
                        await box.pause()
                    self.on_pause(self.workspace_id, True)
            except Exception as exc:
                self.on_pause(self.workspace_id, False)
                LOG.warning("Sandbox pause %s: %s", self.workspace_id[:8], type(exc).__name__)
            finally:
                self._set_lease(None)
                await box.close()

    @property
    def files(self):
        return self._sandbox.files

    async def execute(self, script):
        # Keep the SDK's error and exit_code fields separate. Never retry a
        # command after dispatch, even on a broken stream or unknown result.
        opts = RunCommandOpts(timeout=timedelta(seconds=COMMAND_SECONDS))
        chunks = []
        remaining = 16384

        async def collect(msg):
            nonlocal remaining
            if remaining and msg.text:
                part = msg.text[:remaining]
                chunks.append(part)
                remaining -= len(part)

        handlers = ExecutionHandlers(
            on_stdout=collect, on_stderr=collect, skip_accumulation=True,
        )
        try:
            async with asyncio.timeout(COMMAND_SECONDS + 5):
                result = await self._sandbox.commands.run(script, opts=opts, handlers=handlers)
        except Exception as exc:
            raise UnknownCommandOutcome() from exc
        return result, "\n".join(chunks)


class CodeManager(OpenSandboxWorkspaceManager):
    """The pinned manager has no public factory for a custom workspace."""

    def __init__(self, cfg, image, target, on_pause):
        rules = [NetworkRule(action="allow", target=target)] if target else []
        self.spec = dict(
            image=image, protocol="https", domain=cfg["domain"],
            timeout_seconds=300, renew_interval_seconds=0,
            resource={"cpu": str(cfg.get("cpu", 1)), "memory": str(cfg.get("memory", 1)) + "Gi"},
            network_policy=NetworkPolicy(defaultAction="deny", egress=rules),
        )
        idle = cfg.get("idleSeconds", 90)
        super().__init__(
            isolation=IsolationPolicy.PER_SESSION, ttl=idle, sweep_interval=5,
            **self.spec,
        )
        self.profile = fingerprint(cfg)
        self.connection = connection(cfg)
        self.on_pause = on_pause
        self.mode = "reused"

    async def _build_and_start(self, *, workspace_id, user_id, agent_id):
        ws = CodeWorkspace(
            workspace_id=workspace_id, **self.spec,
            sandbox_metadata={"agentscope.user.id": user_id, "agentscope.agent.id": agent_id},
        )
        ws.connection = self.connection
        ws.on_pause = self.on_pause
        try:
            await ws.initialize()
        except BaseException:
            async with asyncio.timeout(20):
                await self._dispose_uninitialized(ws)
            raise
        self.mode = "created" if ws._sandbox_created else "restored"
        return ws

    def touch(self, ws):
        # Upstream TTL starts at acquisition. Count idle time from completion
        # while lease_workspace still holds the entry against eviction.
        self._cache[ws.workspace_id] = (ws, time.monotonic())

    async def shutdown(self):
        try:
            await self.__aexit__(None, None, None)
        finally:
            await self.connection.transport.aclose()


class SandboxRuntime:
    def __init__(self, db, profiles, *, stores=lambda: ("",)):
        self.stores = stores
        self.db = db
        self.profiles = profiles
        self.managers = {}
        self.locks = WeakValueDictionary()
        self.sweep_lock = asyncio.Lock()

    def lock(self, key):
        return self.locks.setdefault(key, asyncio.Lock())

    async def __aenter__(self):
        self.loop = asyncio.get_running_loop()
        for store in self.stores():
            try:
                with mt.use(store):
                    self._recover()
            except sqlite3.Error:
                if not store:
                    raise
                LOG.exception("Tenant workspace database unavailable")
        self.stop = asyncio.Event()
        self.reaper = asyncio.create_task(self._sweep())
        return self

    def _recover(self):
        with self.db(True) as c:
            # Only idle bindings may be reattached. A crash while a command
            # was in flight leaves an unknown outcome, never a retryable job.
            c.execute("""update jobs set status='unknown', output='沙箱任务中断，请核对结果'
                         where status='running' and json_extract(body,'$.kind')='代码'""")
            c.execute("""update sandbox_workspaces set state='purge',due=0
                         where state='running'""")

    async def __aexit__(self, *exc):
        self.stop.set()
        await self.reaper
        await asyncio.gather(*(m.shutdown() for m in self.managers.values()))
        self.managers.clear()

    def submit(self, *args):
        # Only called by the synchronous job worker, never the ASGI loop.
        return asyncio.run_coroutine_threadsafe(self.run(*args), self.loop).result()

    def office(self, cfg, owner, fid, operation):
        image = cfg["officeImage"]
        identity = (*owner[:2], fid, secrets.token_hex(16), 0)
        task = self.use(cfg, image, identity, "Office", "", None, operation)
        return asyncio.run_coroutine_threadsafe(task, self.loop).result()

    def paused(self, wid, ok):
        with self.db(True) as c:
            c.execute("""update sandbox_workspaces set state=?,due=?,retries=?
                         where wid=? and state='idle'""",
                      ("paused" if ok else "idle", 0 if ok else time.time() + 5,
                       0 if ok else 1, wid))

    def claim(self, key, identity, cfg, lang, retain, limit):
        t, u, sid, job, _ = identity
        now = time.time()
        with self.db(True) as c:
            slots = mt.limits(c, t).slots
            active = c.execute(
                "select count(*) from sandbox_workspaces where t=? and state='running'", (t,)
            ).fetchone()[0]
            if active >= slots:
                raise WorkspaceLimit()
            c.execute("""update sandbox_workspaces set state='purge',due=0
                         where binding=? and expires<=? and state in ('idle','paused')""",
                      (key, now))
            row = c.execute("""select * from sandbox_workspaces
                               where binding=? and state!='purge'""", (key,)).fetchone()
            if row:
                if row["state"] == "running":
                    raise RuntimeError("workspace is busy")
                c.execute("update sandbox_workspaces set state='running',job=? where wid=?",
                          (job, row["wid"]))
                return row["wid"], row["remote"]
            if c.execute("select count(*) from sandbox_workspaces where t=?", (t,)).fetchone()[0] >= limit:
                raise WorkspaceLimit()
            wid = secrets.token_hex(16)
            c.execute("insert into sandbox_workspaces values(?,?,?,?,?,?,?,'running',?,?,0,0,?,null)",
                      (wid, key, t, u, sid, lang, cfg["domain"], now, now + retain, job))
            return wid, None

    async def drop(self, wid):
        item = self.managers.pop(wid, None)
        if item:
            await item.shutdown()

    async def run(self, cfg, image, identity, lang, source, allow, script):
        async def execute(ws, mode):
            with self.db(True) as c:
                c.execute("insert into sandbox_events values(?,?)", (identity[3], mode))
            result, data = await ws.execute(script)
            if result.exit_code is None or result.exit_code < 0 or (result.error and not result.exit_code):
                raise UnknownCommandOutcome()
            data = data.replace(source, "[内网制品源]").replace(
                urlsplit(source).hostname, "[内网代理]"
            )[:16000]
            return data, bool(result.error or result.exit_code)

        target = urlsplit(source).hostname if allow else None
        return await self.use(cfg, image, identity, lang, source, target, execute)

    async def use(self, cfg, image, identity, lang, source, target, operation):
        t, u, sid, job, rev = identity
        idle, retain, limit = await asyncio.to_thread(settings, cfg)
        key = digest(t, u, sid, rev, lang, cfg["domain"], image, source, target,
                     cfg.get("cpu", 1), cfg.get("memory", 1))
        async with self.lock(key):
            wid, previous = self.claim(key, identity, cfg, lang, retain, limit)
            dispatched = False
            try:
                manager = self.managers.get(wid)
                if manager and manager.profile != fingerprint(cfg):
                    await self.drop(wid)
                    manager = None
                if not manager:
                    def paused(binding, ok, store=mt.shard.get()):
                        with mt.request_scope(store, None):
                            self.paused(binding, ok)
                    manager = CodeManager(cfg, image, target, paused)
                    self.managers[wid] = await manager.__aenter__()
                manager.mode = "reused"
                async with asyncio.timeout(270):
                    async with manager.lease_workspace(
                        digest(t, u)[:32], "agentops-office" if lang == "Office" else "agentops-code",
                        sid, workspace_id=wid
                    ) as ws:
                        mode = manager.mode
                        if previous and previous != ws.sandbox_id:
                            mode = "recreated"
                        with self.db(True) as c:
                            c.execute("update sandbox_workspaces set remote=? where wid=?",
                                      (ws.sandbox_id, wid))
                        dispatched = True
                        value = await operation(ws, mode)
                        manager.touch(ws)
                        now = time.time()
                        with self.db(True) as c:
                            c.execute("""update sandbox_workspaces set state='idle',last_use=?,
                                         expires=?,due=?,retries=0 where wid=?""",
                                      (now, now + retain, now + idle, wid))
                        return value
            except BaseException:
                # Preserve a previous workspace after a failed reconnect.
                state = "idle" if previous and not dispatched else "purge"
                with self.db(True) as c:
                    c.execute("update sandbox_workspaces set state=?,due=0 where wid=?", (state, wid))
                await self.drop(wid)
                raise

    async def _sweep(self):
        while not self.stop.is_set():
            try:
                await self.sweep()
            except Exception as exc:
                LOG.warning("Sandbox maintenance: %s", type(exc).__name__)
            try:
                await asyncio.wait_for(self.stop.wait(), 5)
            except TimeoutError:
                pass

    async def sweep(self):
        async with self.sweep_lock:
            for store in self.stores():
                try:
                    with mt.use(store):
                        await self._scan()
                except sqlite3.Error:
                    LOG.exception("Tenant workspace database unavailable")

    async def _scan(self):
        now = time.time()
        with self.db() as c:
            items = c.execute("""select wid,binding,state,expires from sandbox_workspaces where
                (state='purge' and due<=?) or (state in ('idle','paused') and expires<=?)
                or (state='idle' and due<=?) or state='paused'""", (now, now, now)).fetchall()
        async def maintain(item):
            if item["state"] == "paused" and item["expires"] > now and item["wid"] not in self.managers:
                return
            lock = self.lock(item["binding"])
            if not lock.locked():
                async with lock:
                    await self._maintain(item["wid"])

        for start in range(0, len(items), 8):
            if self.stop.is_set():
                break
            await asyncio.gather(*(maintain(item) for item in items[start:start + 8]))

    async def _maintain(self, wid):
        now = time.time()
        with self.db(True) as c:
            c.execute("""update sandbox_workspaces set state='purge',due=0
                         where wid=? and state in ('idle','paused') and expires<=?""", (wid, now))
            row = c.execute("select * from sandbox_workspaces where wid=?", (wid,)).fetchone()
        if not row or row["state"] == "running":
            return
        if row["state"] == "paused":
            await self.drop(wid)
            return
        if row["due"] > now:
            return
        purge = row["state"] == "purge"
        try:
            if not purge and wid in self.managers:
                # The official sweeper normally pauses first. The wall-clock
                # check also covers time spent executing a long command.
                await self.drop(wid)
                return
            await self.drop(wid)
            cfg = self.profiles(row["t"])["sandbox"]
            await asyncio.to_thread(settings, cfg)
            if cfg["domain"] != row["domain"]:
                raise PermissionError("sandbox endpoint changed")
            async with asyncio.timeout(20):
                await self._remote(cfg, wid, purge)
            with self.db(True) as c:
                if purge:
                    c.execute("delete from sandbox_workspaces where wid=?", (wid,))
                else:
                    c.execute("""update sandbox_workspaces set state='paused',retries=0
                                 where wid=? and state='idle'""", (wid,))
        except Exception as exc:
            attempts = row["retries"] + 1
            with self.db(True) as c:
                c.execute("update sandbox_workspaces set retries=?,due=? where wid=?",
                          (attempts, now + min(300, 5 * 2 ** min(attempts, 6)), wid))
            LOG.warning("Sandbox cleanup %s attempt %d: %s", wid[:8], attempts, type(exc).__name__)

    @staticmethod
    async def _remote(cfg, wid, purge):
        config = connection(cfg)
        try:
            async with await SandboxManager.create(connection_config=config) as api:
                page = await api.list_sandbox_infos(SandboxFilter(metadata={META: wid}))
                for box in page.sandbox_infos:
                    if (box.metadata or {}).get(META) != wid:
                        raise PermissionError("unexpected sandbox ownership")
                    try:
                        if purge:
                            await api.kill_sandbox(box.id)
                        elif box.status.state == "Running":
                            await api.pause_sandbox(box.id)
                        elif box.status.state != "Paused":
                            raise RuntimeError("sandbox transitioning")
                    except Exception as exc:
                        if getattr(exc, "status_code", None) != 404:
                            raise
                if page.pagination.has_next_page:
                    raise RuntimeError("more sandboxes to clean")
        finally:
            await config.transport.aclose()


class WorkspaceLimit(RuntimeError):
    pass


class UnknownCommandOutcome(RuntimeError):
    pass
