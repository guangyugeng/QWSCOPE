import unittest,os,tempfile,json,subprocess,threading,sys
from pathlib import Path
from http.server import BaseHTTPRequestHandler,HTTPServer
from ops import Ops,gate
from ledger import render
from grafana import dashboard

class Tests(unittest.TestCase):
    def setUp(self):
        self.o=Ops({('a','u'),('b','u')})
        self.s=self.o.scope('a','u')
        self.o.register(self.s,{'paths':{'/items':{'get':{'operationId':'list'},'post':{'operationId':'write'}}}},{('get','/items','list')})
    def test_roles(self):
        with self.assertRaises(PermissionError): self.o.scope('a','x')
    def test_route(self):
        self.assertEqual(list(self.o.db[self.s,'tools']),['list'])
    def test_invoke(self):
        self.o.db[self.s,'docs']=['a','ab','b']
        self.o.db[self.s,'memory']=['pref']
        def call(s):
            return self.o.call('a','u',s,'a',lambda q,h,m,d,r:(len(h),m,d,r),'list',lambda r,q:r)[1]
        self.assertEqual(call('1'),(0,['pref'],['a','ab'],('get','/items')))
        self.assertEqual(call('1')[0],1)
        self.assertEqual(call('2')[0],0)
        self.assertFalse(self.o.metrics('b').strip())
        self.assertIn('agentops_calls_total',self.o.metrics('a'))
    def test_scope(self):
        with self.assertRaises(KeyError):self.o.call('b','u','1','x',None,'list',None)
        self.assertIn('status="error"',self.o.metrics('b'))
    def test_a2a(self):
        key=('a','u','remote','1')
        self.o.delegate(*key,lambda *_:dict(state='working'))
        self.o.delegate(*key,None)
        self.o.sync(*key,dict(state='completed',result=42))
        self.assertEqual(self.o.sync(*key,dict(state='working'))['result'],42)
    def test_gate(self):
        r=dict(cases=10,passed=9,isolation_errors=0,p95=15)
        self.assertTrue(gate(r,r))
        self.assertFalse(gate(r,dict(r,isolation_errors=1)))
    def test_ledger(self):
        rows=json.loads(Path('pairs.json').read_text())
        self.assertIn('275 Token',render(rows,'demo'))
        with self.assertRaises(ValueError):render(rows*2,'demo')
    def test_grafana(self):
        self.assertEqual(json.loads(Path('Grafana-AgentOps.json').read_text()),dashboard)
    def test_gym(self):
        class Bridge(BaseHTTPRequestHandler):
            def do_POST(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(dict(answer='ok',trace_id=self.headers['traceparent'].split('-')[1])).encode())
        with HTTPServer(('127.0.0.1',0),Bridge) as server,tempfile.TemporaryDirectory() as d:
            threading.Thread(target=server.handle_request,daemon=True).start()
            f=Path(d)/'result'
            p='00-'+'a'*32+'-'+'b'*16+'-01'
            subprocess.run([sys.executable,'run_agent.py'],input=json.dumps(dict(input={'query':'test'},control=dict(traceparent=p,result_file=str(f)))),text=True,check=True,env=dict(os.environ,GYM_CHAT_URL=f'http://127.0.0.1:{server.server_port}/chat'))
            self.assertEqual(json.loads(f.read_text())['actual_trace_id'],'a'*32)
    def test_apply(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'prompts').mkdir()
            (root/'prompts/system.md').write_text('v2')
            subprocess.run(['sh',str(Path('apply_hook.sh').resolve())],env=dict(os.environ,GYM_STAGING_DIR=d),cwd=d,check=True)
            self.assertEqual((root/'system.md').read_text(),'v2')
