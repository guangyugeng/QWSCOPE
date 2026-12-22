"""Local contracts. The caller supplies a trusted identity and transports."""
from collections import Counter
from uuid import uuid4
from time import monotonic
from contextlib import contextmanager
import json

class Ops:
    def __init__(self,members):
        self.members=members
        self.db={}
        self.events=[]
        self.tasks={}
        self.calls=Counter()
        self.elapsed=Counter()

    def scope(self,tenant,user):
        if (tenant,user) not in self.members:raise PermissionError()
        return tenant,user

    @contextmanager
    def span(self,scope,run,layer):
        started=monotonic()
        state='ok'
        try:yield
        except Exception:
            state='error'
            raise
        finally:
            ms=(monotonic()-started)*1000
            self.events.append((scope,run,layer,state,ms))
            self.calls[scope[0],layer,state]+=1
            self.elapsed[scope[0],layer]+=ms

    def metrics(self,tenant):
        lines=[]
        for (ten,layer,state),n in self.calls.items():
            if ten==tenant:
                lines.append(f'agentops_calls_total{{layer={json.dumps(layer)},status="{state}"}} {n}')
        for (ten,layer),ms in self.elapsed.items():
            if ten==tenant:
                lines.append(f'agentops_duration_ms_total{{layer={json.dumps(layer)}}} {ms}')
        return '\n'.join(lines)+'\n'

    def run_step(self,tenant,user,run,task,payload,clients,policies):
        from router import dispatch
        scope=self.scope(tenant,user)
        allowed=policies.get(tenant,())
        audit=self.db.setdefault((scope,'routing',run),[])
        with self.span(scope,run,'Router'):
            return dispatch(task,allowed,clients,payload,audit)

    def register(self,scope,spec,approved):
        routes={}
        for path,methods in spec['paths'].items():
            for method,op in methods.items():
                if method not in ('get','post') or 'operationId' not in op:continue
                name=op['operationId']
                if (method,path,name) not in approved:continue
                if name in routes:raise ValueError(name)
                routes[name]=(method,path)
        self.db[scope,'tools']=routes

    def call(self,tenant,user,session,q,agent,tool,transport):
        scope=self.scope(tenant,user)
        run=uuid4().hex
        with self.span(scope,run,'Runtime'):
            with self.span(scope,run,'Memory'):
                history=self.db.get((scope,'session',session),[])
                memory=self.db.get((scope,'memory'),[])
            with self.span(scope,run,'Knowledge'):
                docs=sorted(self.db.get((scope,'docs'),[]),key=lambda d:d.count(q),reverse=True)
                evidence=[d for d in docs if q in d][:3]
            with self.span(scope,run,'Gateway'):
                route=self.db[scope,'tools'][tool]
            with self.span(scope,run,'Tool'):
                result=transport(route,q)
            with self.span(scope,run,'Model'):
                answer=agent(q,history,memory,evidence,result)
            self.db[scope,'session',session]=history+[(q,answer)]
            return run,answer

    def delegate(self,tenant,user,remote,request_id,send):
        scope=self.scope(tenant,user)
        key=scope,remote,request_id
        if key not in self.tasks:
            self.tasks[key]=dict(state='submitted')
            with self.span(scope,request_id,'A2A'):
                self.tasks[key]=send(remote,request_id)
        return self.tasks[key]

    def sync(self,tenant,user,remote,request_id,status):
        key=self.scope(tenant,user),remote,request_id
        if self.tasks[key]['state'] not in ('completed','failed','canceled'):
            if status['state'] not in ('working','completed','failed','canceled'):raise ValueError()
            self.tasks[key]=status
        return self.tasks[key]

def gate(baseline,candidate):
    return bool(candidate['cases']>0 and candidate['passed']<=candidate['cases']
        and candidate['cases']==baseline['cases'] and candidate['passed']>=baseline['passed']
        and candidate['isolation_errors']==0 and 0<candidate['p95']<=1.1*baseline['p95'])
