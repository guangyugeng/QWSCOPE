from night import *
import unittest,tempfile
class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=self.tmp.name+'/jobs.sqlite'
        self.n=Night(self.path)
        self.n.stage('a','v1',['x','y'])
        self.n.approve('a','v1')
        self.a={'x':lambda k:1,'y':lambda k:2}
    def tick(self,h=23,l=30,v='v1',t='a'):
        return self.n.tick(t,v,datetime.fromisoformat(f'2026-12-{22+(h<12)}T{h:02}:00+08:00'),l,self.a)
    def test_times(self):
        self.assertEqual([self.tick(h) for h in [21,22,0,1,6]],['closed','checkpoint','finished','done','closed'])
    def test_pressure(self):
        self.assertEqual([self.tick(l=p) for p in [None,60,55,75,69,54]],['missing','paused','checkpoint','paused','paused','finished'])
    def test_resume(self):
        self.tick()
        self.n.db.close();self.n=Night(self.path)
        self.assertEqual(self.tick(2,v='v2'),'finished')
    def test_tenant(self):
        self.n.stage('b','v1',['x'])
        self.assertEqual(self.tick(t='b'),'unapproved')
    def test_replay(self):
        self.a['x']=lambda k:1/0
        with self.assertRaises(ZeroDivisionError):self.tick()
        self.a['x']=lambda k:3
        self.assertEqual(self.tick(),'checkpoint')
    def test_draft(self):
        w=json.loads(Path('workflow.json').read_text())
        with self.assertRaises(ValueError):compile_sop(w)
        w['status']='completed'
        for n in w['nodes']:n['status']='completed'
        self.assertEqual(len(compile_sop(w)['data']['steps']),3)
        w['edges']=[]
        with self.assertRaises(ValueError):compile_sop(w)
