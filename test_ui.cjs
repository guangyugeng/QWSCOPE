// Offline render checks using an in-memory view fixture.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict')
async function check(role){
 const nodes={}
 const el=id=>nodes[id]??={close(){},insertAdjacentHTML(){},dataset:{},selectedIndex:0,innerHTML:""}
 const state={admin:role,t:'demo',u:'tester',totals:{},sessions:[{id:'sid',name:'x',rev:0}],policy:{start:22,end:6,load:70,limit:3},options:{PyPI:[],npm:[],Maven:[],OCI:[]},models:[],services:[],timers:[],members:[],audit:[],docs:[],jobs:[]}
 let context=vm.createContext({document:{querySelector:el,body:{classList:{remove(){}}}},window:{},location:{pathname:role?'/admin':'/user'},sessionStorage:{clear(){}},clearTimeout,fetch:async()=>({ok:true,json:async()=>state})})
 vm.runInContext(fs.readFileSync('static/app.js','utf8'),context)
 await context.go('首页')
 const names=Array.from(nodes.nav.innerHTML.matchAll(/onclick="go\('([^']+)'\)"/g),m=>m[1])
 assert(names.includes('代码沙箱'))
 assert.equal(names.includes('沙箱制品源'),!!role)
 assert(!names.includes('AgentTeams'))
 for(const name of names){
  nodes.main.innerHTML=''
  await context.go(name)
  assert(nodes.main.innerHTML.length>10,name)
  for(const btn of nodes.main.innerHTML.matchAll(/onclick="([^"]*)"/g))new Function(btn[1])
 }
 console.log(role?'管理员':'用户',names.length,'个导航页面渲染通过')
}
check(0).then(()=>check(1))
