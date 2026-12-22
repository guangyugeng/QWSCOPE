"""Single-process contract examples. Scope is supplied by trusted auth middleware."""

from dataclasses import dataclass
from threading import Lock
from uuid import uuid4
from time import time
from urllib.request import Request, urlopen
import json


@dataclass(frozen=True)
class Scope:
    tenant: str
    user: str
    agent: str
    session: str


class Store:
    def __init__(self):
        self.lock = Lock()
        self.archive = {}
        self.pending = {}
        self.versions = {}

    def stash(self, scope, value):
        ref = uuid4().hex
        self.archive[scope, ref] = value
        return ref

    def recover(self, scope, ref):
        return self.archive[scope, ref]

    def commit(self, scope, revision, proposal):
        with self.lock:
            if self.versions.get(scope, (0, None))[0] != revision:
                return False
            self.versions[scope] = (revision + 1, proposal)
            return True

    def ask(self, scope, run, action, ttl=300):
        ticket = uuid4().hex
        with self.lock:
            self.pending[ticket] = (scope, run, action, time() + ttl)
        return ticket

    def consume(self, ticket, scope, run, action):
        # action is an immutable canonical string including policy version and args.
        with self.lock:
            record = self.pending.get(ticket)
            if not record or record[:3] != (scope, run, action) or time() >= record[3]:
                return False
            del self.pending[ticket]
            return True


def valid(p):
    return type(p) in (float, int) and 0 <= p <= 1


def review(rule, risk):
    if rule == "deny":
        return "deny"
    if rule == "allow" and valid(risk) and risk < 0.02:
        return "allow"
    return "ask"


