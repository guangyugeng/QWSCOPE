const {chromium}=require("playwright")
const assert=require('node:assert/strict')
const {spawn,execFileSync}=require("child_process")
const fs=require("fs")
// Optional offline acceptance test. Uses an existing Chromium and Playwright.
const {join}=require('node:path')
const {tmpdir}=require('node:os')
const {once}=require('node:events')
const {setTimeout:wait}=require('node:timers/promises')
const py=process.env.TEST_PYTHON || '.venv/bin/python'

async function run(){
 const where=fs.mkdtempSync(join(tmpdir(),'token-admin-'))
 const env={...process.env,AGENTOPS_OTLP_URL:"",WORKERS:"0",DB:join(where,'test.db'),CONFIG:join(where,'config.json'),
            PORT_FILE:join(where,'port')}
 let svc,browser
 try {
  fs.writeFileSync(env.CONFIG, JSON.stringify({test:{gateway:{models:{"Qwen-Fast-local":"fast"}}}}))
  const admin=execFileSync(py,['server.py','admin','test','ops'],{env,encoding:'utf8'}).trim()
  const user=execFileSync(py,['server.py','user','test','bob'],{env,encoding:'utf8'}).trim()
  execFileSync(py,['-c',`
import server, time
from token_governance import insert,identity,Policy
p=Policy()
with server.db() as directory:
    store=server.mt.tenant(directory,'test')['store']
with server.mt.use(store), server.db(True) as c:
    for i,state in enumerate(['missing','ok','error','ok']):
        event=str(i)
        insert(c,'test',event,time.time(),identity(p,'bob','助手','job'+event,'Qwen-Fast-local'),
               p,'local',state,total=12 if state=='ok' else 0,decision='allow',reserved=99 if not i else 0,
               latency=100,reason='输出达到长度上限' if i==3 else '')
        server.tg.insights.record(c,'test',event,dict(truncated=int(i==3), eligible=1))
`],{env})
   svc=spawn(py,['-c',`
import os,socket,uvicorn,server
from pathlib import Path
with socket.socket() as sock:
    sock.bind(("127.0.0.1",0))
    Path(os.environ["PORT_FILE"]).write_text(str(sock.getsockname()[1]))
    uvicorn.Server(uvicorn.Config(server.app,log_level="warning")).run(sockets=[sock])
`],{env,stdio:['ignore','ignore','inherit']})
   browser=await chromium.launch({executablePath:process.env.CHROMIUM_BIN,args:["--disable-dev-shm-usage"]})
   const page=await browser.newPage({viewport:{width:1430,height:980}})
   const errors=[], posts=[]
   page.on("request",r=>{if(r.method()==='POST'&&r.url().endsWith('/governance/policy')) posts.push(r.url())})
   page.on("pageerror",e=>errors.push(e.message))
   page.setDefaultTimeout(5000)
   let url
   for(let i=0;i<100;i++){
     if(svc.exitCode!==null) throw Error('Temporary server stopped')
     if(fs.existsSync(env.PORT_FILE)){
       const port=Number(fs.readFileSync(env.PORT_FILE,'utf8'))
       if(port){
         const target='http://127.0.0.1:'+port+'/admin'
         try{if((await fetch(target)).ok){url=target;break}}catch{}
       }
     }
     await wait(150)
   }
   assert.ok(url,'Temporary server not ready')
   const open=async()=>{
    await page.locator('summary',{hasText:'服务治理'}).click()
    await page.locator('nav button',{hasText:'Token 治理'}).click()
    await page.locator('[data-tab="3"]').click()
    await page.locator('[name="simple_output"]').waitFor()
   }
   await page.goto(url)
   await page.fill('#token',admin)
   await page.getByText("进入控制台 →").click()
   await open()
   for(const k of ['personal_cache','focus_excerpt','optimize'])await page.locator('[name="'+k+'"]').check()
   await page.fill('[name="simple_output"]','192')
   await page.fill('[name="cache_seconds"]','300')
   await page.getByText(/有未保存的修改/).waitFor()
   await page.locator('#tg-policy').evaluate(f=>{f.requestSubmit();f.requestSubmit()})
   await page.getByText(/v1 · 保存后/).waitFor()
   assert.equal(posts.length,1)
   await page.reload()
   await open()
   assert.equal(await page.inputValue('[name="simple_output"]'),'192')
   assert.equal(await page.inputValue('[name="cache_seconds"]'),'300')
   assert(await page.isChecked('[name="personal_cache"]'))
   await page.getByText("试算已生效策略").click()
   await page.check('[name="simple_chat"]')
   await page.locator('#tg-trial button').click()
   await page.locator('[role="status"]',{hasText:'192'}).waitFor()
   await page.keyboard.press('Escape')
   await page.setViewportSize({width:390,height:844})
   await page.locator('main').evaluate(e=>{e.scrollTop=0})
   const overflow=await page.locator("main").evaluate(e=>e.scrollWidth-e.clientWidth)
   assert.equal(overflow,0)
   const tab=async n=>{
      await page.locator('.tg-tabs [data-tab="'+n+'"]').click()
      await page.locator('.tg-tabs .chosen[data-tab="'+n+'"]').waitFor()
   }
   for(const key of ['missing','failed','truncated']){
     await page.locator('[data-issue="'+key+'"]').click()
     await page.locator('#tg-filter').waitFor()
     assert.equal(await page.locator('[name="异常类别"]').inputValue(),key)
     assert.equal(await page.locator('#tg-body tbody tr').count(),1)
     await page.locator('[data-info="0"]').click()
     await page.locator('dialog h2',{hasText:'调用明细'}).waitFor()
     await page.keyboard.press('Escape')
     await tab(3)
   }
   for(const width of [390,320]){
     await page.setViewportSize({width,height:844})
     for(let i=0;i<6;i++){
        await tab(i)
        const dims=await page.locator('main').evaluate(e=>[e.clientWidth,e.scrollWidth])
        assert.equal(dims[0],dims[1],'overflow '+width+' tab '+i+' '+dims)
     }
   }
   await tab(2)
   await page.fill('[name="daily"]','51515')
   await page.getByText('保存策略',{exact:true}).click()
   await page.getByText(/v2 · 保存后/).waitFor()
   await tab(3)
   assert.equal(await page.inputValue('[name="simple_output"]'),'192')
   await page.fill('[name="simple_output"]','201')
   const base=url.replace('/admin','/api/governance/')
   const headers={Authorization:'Bearer '+admin,'Content-Type':'application/json'}
   const latest=async()=> (await fetch(base+'overview?view=quota',{headers})).json()
   const p=(await latest()).policy
   assert.equal(p.daily,51515)
   assert.equal((await fetch(base+'policy',{headers,method:'POST',body:JSON.stringify({...p,daily:51516})})).status,200)
   await page.getByText('保存策略',{exact:true}).click()
   await page.getByText(/未保存 · 策略已由其他管理员/).waitFor()
   assert.equal(await page.inputValue('[name="simple_output"]'),'201')
   assert.equal((await latest()).policy.simple_output,192)
   page.once('dialog',d=>d.dismiss())
   await page.locator('.tg-tabs [data-tab="1"]').click()
   assert.equal(await page.inputValue('[name="simple_output"]'),'201')
   page.once('dialog',d=>d.accept())
   await tab(2)
   assert.equal(await page.inputValue('[name="daily"]'),'51516')
   await page.setViewportSize({width:1430,height:980})
   await page.getByText('退出',{exact:true}).click()
   await page.fill('#token',user)
   await page.getByText('进入控制台 →').click()
   await page.locator('nav details').first().waitFor({state:'attached'})
   assert.equal(await page.locator('nav').getByText('Token 治理').count(),0)
   const denied=await page.evaluate(async()=>{
    const headers={Authorization:'Bearer '+sessionStorage.token,'Content-Type':'application/json'}
    const statuses=[]
    for(const path of ['overview?view=monitor','analysis?panel=true','economy','events?issue=missing','policy']){
      const r=await fetch('/api/governance/'+path,{headers,...(path==='policy'?{method:'POST',body:'{}'}:{})})
      statuses.push(r.status)
    }
    return statuses
   })
   assert.deepEqual(denied,[403,403,403,403,403])
   console.log('6 tabs 320/390, 3 filtered drilldowns, double submit, 409, cancel, reload, user GET/POST 403 verified')
   assert.deepEqual(errors,[])
   console.log("Chromium desktop + 390px, policy persistence, preview, ordinary user verified")
 } finally {
   if(svc && svc.exitCode===null && svc.signalCode===null){
     const stopped=once(svc,'exit')
     svc.kill()
     await stopped
   }
   fs.rmSync(where,{recursive:true,force:true})
   await browser?.close()
 }
}
run().catch(e=>{console.error(e);process.exitCode=1})
