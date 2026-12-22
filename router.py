"""Policy aliases and synthetic dimensionless costs. No provider credentials."""
from itertools import product
from dataclasses import dataclass,asdict
from pathlib import Path
import json

ROLES={'leader':'团队负责人','worker':'执行员','reviewer':'复核员'}
TASKS={'plan':'拆解任务','chat':'日常问答','code':'代码编写','vision':'图片理解','review':'质量复核','retrieve':'文档向量化','rank':'检索重排'}
# alias, task types, local, maximum input+output, quality tier, cost per 1k
POOL=[
 ('Qwen-Embed-local','retrieve',True,8000,2,1),
 ('Qwen-Rerank-local','rank',True,8000,2,1),
 ('Qwen-Fast-local','chat',True,16000,1,2),
 ('Qwen-General','chat plan review',False,64000,2,4),
 ('Qwen-Coder-local','code',True,32000,2,4),
 ('Qwen-Coder-Pro','code',False,128000,3,8),
 ('Qwen-VL-local','vision',True,16000,2,5),
 ('Qwen-VL-Pro','vision',False,64000,3,9),
 ('Qwen-Reason-local','plan review chat code',True,64000,3,10),
 ('Qwen-Reason-Pro','plan review chat code',False,128000,3,9)]
ALL=frozenset(m[0] for m in POOL)

@dataclass(frozen=True)
class Task:
    role:str
    kind:str
    tokens:int=4000
    complex:bool=False
    private:bool=False
    budget:int=50
    batch:bool=False
    busy:bool=False

def route(task,allowed,offline=()):
    t=task
    if t.kind not in TASKS or t.role not in ROLES:raise ValueError('missing task attributes')
    if type(t.tokens)!=int or t.tokens<1 or type(t.budget)!=int or t.budget<0:raise ValueError('invalid capacity')
    if any(type(x)!=bool for x in (t.private,t.complex,t.busy,t.batch)):raise ValueError('expected boolean')
    tier=2 if t.kind in ('rank','retrieve') else 3 if t.complex or t.kind=='review' or (t.role in ('leader','reviewer') and t.kind in ('chat','plan')) else 1
    if t.batch and t.busy:return dict(state='等待低峰',tier=tier,choices=[],excluded={})
    pool=[];excluded={}
    for name,kinds,local,limit,quality,price in POOL:
        cost=(price*t.tokens+999)//1000
        if name not in allowed:continue
        if t.kind not in kinds.split():continue
        if t.private and not local:reason='仅限私有部署'
        elif quality<tier:reason='质量等级不足'
        elif t.tokens>limit:reason='上下文超限'
        elif cost>t.budget:reason='超出预算'
        elif name in offline:reason='服务不可用'
        else:
            pool.append(dict(model=name,cost=cost,local=local))
            continue
        excluded[name]=reason
    pool.sort(key=lambda c:c['cost'])
    return dict(state='可分配' if pool else '无合规候选',tier=tier,choices=pool,excluded=excluded)

class UnavailableBeforeSend(Exception):
    """Only raise before any billable request or side effect."""

def dispatch(task,allowed,clients,payload,audit):
    plan=route(task,allowed,ALL-set(clients))
    audit.append(dict(event='route',**plan))
    for c in plan['choices']:
        name=c['model']
        audit.append(dict(event='select',**c))
        try:return clients[name](payload)
        except UnavailableBeforeSend:
            audit.append(dict(event='unavailable',model=name))
    raise RuntimeError(plan['state'] if not plan['choices'] else '候选均不可用')

def preview():
    table={}
    for role,kind,n,complexity,private,budget in product(ROLES,TASKS,[4000,24000],[0,1],[0,1],[20,50,250]):
        table['/'.join(map(str,[role,kind,n,complexity,private,budget]))]=route(Task(role,kind,n,bool(complexity),bool(private),budget),ALL)
    return dict(roles=ROLES,tasks=TASKS,table=table)

if __name__=='__main__':
    for kind in TASKS:print(kind,route(Task('worker',kind),ALL)['choices'][:1])
