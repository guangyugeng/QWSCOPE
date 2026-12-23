// Offline render checks using an in-memory view fixture.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict')
async function check(role){
 const nodes={}
 const el=id=>nodes[id]??={close(){},focus(){},showModal(){},isConnected:true,insertAdjacentHTML(){},dataset:{},selectedIndex:0,innerHTML:""}
 const state={admin:role,t:'demo',u:'tester',totals:{},sessions:[{id:'sid',name:'x',rev:0}],policy:{start:22,end:6,load:70,limit:3},options:{PyPI:[],npm:[],Maven:[],OCI:[]},models:[],services:[],timers:[],members:[],audit:[],docs:[],jobs:[]}
 Object.assign(state,{items:[],before:"",schema:{},runs:[],records:[],summary:{},recent:[],alerts:[],costs:[],rates:{}})
 let context=vm.createContext({document:{querySelector:el,body:{classList:{remove(){}}}},window:{},location:{pathname:role?'/admin':'/user'},sessionStorage:{clear(){}},AbortController,setTimeout,clearTimeout,fetch:async()=>({ok:true,json:async()=>state})})
 vm.runInContext(fs.readFileSync('static/gallery.js','utf8'),context)
 vm.runInContext(fs.readFileSync('static/console.js','utf8'),context)
 vm.runInContext(fs.readFileSync('static/office.js','utf8'),context)
 Object.assign(state,{versions:[],plans:[],load:30,clock:'12-22 23:00',rev:1})
 vm.runInContext(fs.readFileSync('static/automation.js','utf8'),context)
 vm.runInContext(fs.readFileSync('static/app.js','utf8'),context)
 context.sessionStorage.token='fixture'
 await context.go('首页')
 const names=Array.from(nodes.nav.innerHTML.matchAll(/onclick="go\('([^']+)'\)"/g),m=>m[1])
 assert(names.includes('代码沙箱'))
 assert(names.includes('办公文档'))
 assert.equal(names.includes('沙箱制品源'),!!role)
 assert.equal(names.includes('SOP 与夜间调度'),!!role)
 assert(!names.includes('AgentTeams'))
 assert.equal(names.includes('策略管理'),!!role)
 assert(names.includes('评估实验'))
 for(const name of names)state.schema[name]={}
 state.records.push({kind:'智能体运行时',id:'123',name:'<bad>',spec:{配置:'x'},active:1,rev:1,stamp:42})
 for(const name of names){
  nodes.main.innerHTML=''
  await context.go(name)
  assert(nodes.main.innerHTML.length>10,name)
  if(name==='我的任务')assert(nodes['#sessionJobs'].innerHTML.includes('提交时间'))
  for(const btn of nodes.main.innerHTML.matchAll(/onclick="([^"]*)"/g))new Function(btn[1])
 }
 await context.go('代码沙箱')
 assert(nodes.main.innerHTML.includes('工作区管理'))
 const originalFetch=context.fetch
 const item={wid:'abc123',sid:'sid',u:state.u,lang:'Python',name:'<test>',state:'paused',last_use:1,expires:2}
 context.confirm=()=>true
 context.fetch=async(path,opts)=>{
   if(path==='/api/sandboxes/release'){
     assert.equal(JSON.parse(opts.body).wid,item.wid)
     item.state='purge'
   }else assert.equal(path,'/api/sandboxes')
   return {ok:true,json:async()=>[item]}
 }
 await context.showSandboxes()
 assert(nodes.dialog.innerHTML.includes('已暂停'))
 assert(!nodes.dialog.innerHTML.includes('<test>'))
 await context.releaseSandbox(item.wid)
 assert(nodes.dialog.innerHTML.includes('等待回收'))
 context.fetch=originalFetch
 if(role){
  const steps=context.sopProgress({kind:'SOP',text:'a\n<bad>\nc'},{status:'error',trace:[
   {layer:'Gateway',ms:2,status:'ok'},{layer:'Model',ms:2,status:'ok'},{layer:'Model',ms:3,status:'error'}]})
  assert(steps.includes("完成") && steps.includes("失败") && steps.includes("未执行") && !steps.includes("<bad>"))
  state.versions=[{id:'abc',name:'<bad>',body:'first',rev:1,state:'published',stamp:1,author:'tester'}]
  state.plans=[{id:'plan',sid:'sid',name:'<bad>',sop:'abc',rev:1,enabled:1,u:'tester'}]
  state.runs=[{name:'<bad>',sop:'abc',rev:1,created:1,status:'done'}]
  await context.go('SOP 与夜间调度')
  for(const [i,label] of ['排夜间','暂停','查看详情','保存策略'].entries()){
   vm.runInContext('automation.show('+i+')',context)
   assert(nodes.main.innerHTML.includes(label))
   assert(!nodes.main.innerHTML.includes('<bad>'))
   assert(!nodes.main.innerHTML.includes('PyPI'))
   for(const b of nodes.main.innerHTML.matchAll(/onclick="([^"]*)"/g))new Function(b[1])
  }
 }
 await context.go('应用广场')
 const results=nodes['#gResults']
 const templates=role ? [
  [1,'SQL','智能问数助手','订单表','只读 SQL']
 ] : [
  [0,'故障 工单','装备维修保障智能体','空压机','复验项目'],
  [1,'超时','流程运营管控智能体','采购审批','剩余时间'],
  [2,'mbse 追溯','MBSE需求管理智能体','REQ-01','验证方法'],
  [3,'会议纪要','日常办公智能体','项目例会','负责人']
 ]
 const count=()=>Array.from(results.innerHTML.matchAll(/class="g-card"/g)).length
 assert.equal(count(),role?20:4)
 for(const [index,query,name,sample,rule] of templates){
  await context.go('应用广场')
  nodes['#gSearch'].value=query
  nodes['#gSearch'].oninput()
  assert.equal(count(),1)
  assert(results.innerHTML.includes('openTemplate('+index+')'))
  assert(results.innerHTML.includes(name))
  context.openTemplate(index)
  const detail=nodes.main.innerHTML
  el('#gName').value=detail.match(/id="gName"[^>]*value="([^"]+)"/)[1]
  const prompt=detail.match(/id="gPrompt"[^>]*>([^<]+)<\/textarea>/)[1]
  const example=detail.match(/id="gExample"[^>]*>([^<]+)<\/textarea>/)[1]
  assert.equal(el('#gName').value,name)
  assert(prompt.includes(rule))
  assert(example.includes(sample))
  el('#gPrompt').value=prompt+'（编辑）'
  el('#gExample').value=example+'（补充）'
  nodes['#gCode'].onclick()
  assert(nodes.dialog.innerHTML.includes(rule))
  await nodes['#gSave'].onclick()
  assert.equal(state.docs.at(-1).name,name)
  assert.equal(state.docs.at(-1).body,prompt+'（编辑）')
  await nodes['#gTest'].onclick()
  assert.equal(nodes['#kind'].value,'模型')
  assert.equal(nodes['#text'].value,prompt+'（编辑）\n'+example+'（补充）')
 }
 if(role){
  context.location.pathname='/user'
  await context.go('应用广场')
  assert.equal(count(),4)
  assert(results.innerHTML.includes('MBSE需求管理智能体'))
 }
 nodes['#gSearch'].value='SQL'
 nodes['#gSearch'].oninput()
 assert.equal(count(),0)
 assert(results.innerHTML.includes('没有匹配的模板'))
 console.log(role?'管理员':'用户',names.length,'个导航页面渲染通过')
}
check(0).then(()=>check(1))
