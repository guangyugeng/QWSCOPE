"""Local single-worker policy demonstration. One restartable step per tick."""
import json,sqlite3,math
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
from pathlib import Path

def compile_sop(project):
    nodes={n['id']:n for n in project['nodes']}
    if not nodes or len(nodes)!=len(project['nodes']) or project['status']!='completed' or any(n['status']!='completed' for n in nodes.values()):
        raise ValueError('requires a completed project with unique nodes')
    deps={k:set() for k in nodes}
    for e in project['edges']:
        if e.get('conditional') or e['source'] not in nodes or e['target'] not in nodes:raise ValueError('unsupported edge')
        deps[e['target']].add(e['source'])
    steps=[]
    while deps:
        ready=[k for k,v in deps.items() if not v]
        if len(ready)!=1:raise ValueError('review branches or cycles manually')
        k=ready[0];del deps[k]
        for d in deps.values():d.discard(k)
        steps.append(dict(subject=nodes[k]['name'],description='待审核补充输入、操作、输出和验收条件',
            executor=dict(agent_id='replace-executor',session_key='exec'),
            verifier=dict(type='human',question='交付物是否符合审核标准？')))
    config={'chat_model_config':dict(type='dashscope',credential_id='replace-credential',model='replace-model',parameters={})}
    return {'data':dict(name='draft-'+project['project_id'],steps=steps,session_settings={'exec':config})}

def day_key(now,start=22,end=6,zone='Asia/Shanghai'):
    if now.tzinfo is None or start==end or not (0<=start<24 and 0<=end<24):raise ValueError()
    local=now.astimezone(ZoneInfo(zone))
    if (local.hour-start)%24 >= (end-start)%24:return None
    return (local.date()-timedelta(days=int(local.hour<start))).isoformat()

class Night:
    def __init__(self,path):
        self.db=sqlite3.connect(path)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS sop(tenant TEXT,version TEXT,body TEXT,approved INTEGER,PRIMARY KEY(tenant,version));
        CREATE TABLE IF NOT EXISTS job(tenant TEXT,day TEXT,version TEXT,pos INTEGER,PRIMARY KEY(tenant,day));
        CREATE TABLE IF NOT EXISTS receipt(tenant TEXT,day TEXT,step INTEGER,output TEXT,PRIMARY KEY(tenant,day,step));
        CREATE TABLE IF NOT EXISTS pressure(tenant TEXT PRIMARY KEY,paused INTEGER);
        """)
    def stage(self,tenant,version,steps):
        if not steps or not all(isinstance(k,str) and k for k in steps):raise ValueError()
        with self.db:self.db.execute('INSERT INTO sop VALUES (?,?,?,0)',(tenant,version,json.dumps(steps)))
    def approve(self,tenant,version):
        with self.db:
            if not self.db.execute('UPDATE sop SET approved=1 WHERE tenant=? AND version=?',(tenant,version)).rowcount:raise KeyError()
    def tick(self,tenant,version,now,load,actions,**window):
        day=day_key(now,**window)
        if day is None:return 'closed'
        if type(load) not in (int,float) or not 0<=load<=100:return 'missing'
        c=self.db
        with c:
            c.execute('BEGIN IMMEDIATE')
            paused=(c.execute('SELECT paused FROM pressure WHERE tenant=?',(tenant,)).fetchone() or [1])[0]
            paused=load>=75 or (paused and load>55)
            c.execute('INSERT OR REPLACE INTO pressure VALUES (?,?)',(tenant,int(paused)))
            if paused:return 'paused'
            active=c.execute('SELECT version,pos FROM job WHERE tenant=? AND day=?',(tenant,day)).fetchone()
            version,pos=active or (version,0)
            row=c.execute('SELECT body FROM sop WHERE tenant=? AND version=? AND approved=1',(tenant,version)).fetchone()
            if not row:return 'unapproved'
            steps=json.loads(row[0])
            if pos>=len(steps):return 'done'
            key=(tenant,day,pos)
            if not active:c.execute('INSERT INTO job VALUES (?,?,?,0)',(tenant,day,version))
            result=actions[steps[pos]](key)
            c.execute('INSERT INTO receipt VALUES (?,?,?,?)',(*key,json.dumps(result)))
            c.execute('UPDATE job SET pos=pos+1 WHERE tenant=? AND day=?',(tenant,day))
            return 'finished' if pos+1==len(steps) else 'checkpoint'
