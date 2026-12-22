// Offline render checks using an in-memory view fixture.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict')
async function check(role){
 const nodes={}
 const el=id=>nodes[id]??={close(){},focus(){},showModal(){},isConnected:true,insertAdjacentHTML(){},dataset:{},selectedIndex:0,innerHTML:""}
 const state={admin:role,t:'demo',u:'tester',totals:{},sessions:[{id:'sid',name:'x',rev:0}],policy:{start:22,end:6,load:70,limit:3},options:{PyPI:[],npm:[],Maven:[],OCI:[]},models:[],services:[],timers:[],members:[],audit:[],docs:[],jobs:[]}
 Object.assign(state,{schema:{},runs:[],records:[],summary:{},recent:[],alerts:[],costs:[],rates:{}})
 let context=vm.createContext({document:{querySelector:el,body:{classList:{remove(){}}}},window:{},location:{pathname:role?'/admin':'/user'},sessionStorage:{token:'fixture',clear(){}},clearTimeout,fetch:async()=>({ok:true,json:async()=>state})})
 vm.runInContext(fs.readFileSync('static/gallery.js','utf8'),context)
 vm.runInContext(fs.readFileSync('static/console.js','utf8'),context)
 Object.assign(state,{versions:[],plans:[],load:30,clock:'12-22 23:00',rev:1})
 vm.runInContext(fs.readFileSync('static/automation.js','utf8'),context)
 vm.runInContext(fs.readFileSync('static/app.js','utf8'),context)
 await context.go('首页')
 const names=Array.from(nodes.nav.innerHTML.matchAll(/onclick="go\('([^']+)'\)"/g),m=>m[1])
 assert(names.includes('代码沙箱'))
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
  for(const btn of nodes.main.innerHTML.matchAll(/onclick="([^"]*)"/g))new Function(btn[1])
 }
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
 assert.equal(results.innerHTML.match(/class="g-card"/g).length,20)
 nodes['#gSearch'].value='SQL'
 nodes['#gSearch'].oninput()
 assert.equal(results.innerHTML.match(/class="g-card"/g).length,1)
 context.openTemplate(1)
 el('#gName').value='问数'
 el('#gPrompt').value='只读 SQL'
 el('#gExample').value='订单'
 nodes['#gCode'].onclick()
 assert(nodes.dialog.innerHTML.includes('只读 SQL'))
 await nodes['#gSave'].onclick()
 assert.equal(state.docs[0].name,'问数')
 await nodes['#gTest'].onclick()
 assert.equal(nodes['#kind'].value,'模型')
 assert.equal(nodes['#text'].value,'只读 SQL\n订单')
 console.log(role?'管理员':'用户',names.length,'个导航页面渲染通过')
}
check(0).then(()=>check(1))
