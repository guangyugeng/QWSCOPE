from router import *
from ops import Ops
import unittest

class Routing(unittest.TestCase):
    def test_kinds(self):
        selected={route(Task('worker',k),ALL)['choices'][0]['model'] for k in TASKS}
        self.assertGreaterEqual(len(selected),6)
    def test_quality(self):
        self.assertEqual(route(Task('leader','plan'),ALL)['tier'],3)
        self.assertEqual(route(Task('worker','plan'),ALL)['tier'],1)
    def test_restrict(self):
        self.assertFalse(route(Task('worker','vision',24000,private=True,budget=250),ALL)['choices'])
    def test_batch(self):
        self.assertEqual(route(Task('worker','chat',batch=True,busy=True),ALL)['state'],'等待低峰')
    def test_cheap(self):
        self.assertFalse(route(Task('worker','code',budget=1),ALL)['choices'])
    def test_offline(self):
        audit=[]
        def down(x):raise UnavailableBeforeSend()
        result=dispatch(Task('worker','code'),ALL,{'Qwen-Coder-local':down,'Qwen-Coder-Pro':lambda x:x+1},1,audit)
        self.assertEqual(result,2)
        self.assertEqual(audit[-1]['model'],'Qwen-Coder-Pro')
    def test_no_replay(self):
        def timeout(x):raise TimeoutError()
        with self.assertRaises(TimeoutError):
            dispatch(Task('worker','code'),ALL,{'Qwen-Coder-local':timeout,'Qwen-Coder-Pro':lambda x:1},1,[])
    def test_tenant(self):
        api=Ops({('a','u'),('b','u')})
        args=('u','r',Task('worker','code'),'test',{'Qwen-Coder-local':lambda x:True},{'a':ALL})
        self.assertTrue(api.run_step('a',*args))
        with self.assertRaises(RuntimeError):api.run_step('b',*args)
    def test_matrix(self):
        for key,p in preview()['table'].items():
            _,kind,n,complexity,private,budget=key.split('/')
            for c in p['choices']:
                self.assertLessEqual(c['cost'],int(budget))
                if private=='1':self.assertTrue(c['local'])
