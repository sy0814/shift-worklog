// 在 frontend 运行 node scripts/check-outbox-dept.cjs。
// 只替换存储、Pinia、网络等外部依赖。模拟同一管理员切换车间，检查请求发出前的车间头。
const fs = require('node:fs'), vm = require('node:vm')
const read = file => fs.readFileSync(__dirname+'/../src/'+file+'.js','utf8').replace(/^import .*$/gm,'').replace(/^export /gm,'')
const auth = {user:{id:7},dept:1}
const storage = {token:'test-only',dept:'1'}
let pending, request, intercept
const api = {interceptors:{request:{use:fn=>intercept=fn}},
  post:async(url,data,cfg)=>{ request=intercept({headers:{},...cfg,url,data});return {data:{id:123}} }}
const env = vm.createContext({
  localStorage:{getItem:k=>storage[k]},navigator:{onLine:false},
  defineStore:(_,s)=>Object.assign(s.state(),s.actions),useAuth:()=>auth,
  axios:{create:()=>api},putEntry:async e=>{pending=structuredClone(e)},
  getEntries:async()=>pending?[structuredClone(pending)]:[], deleteEntry:async()=>{pending=null},
  setTimeout,clearTimeout
})
const source = read('dept')+'\n'+read('api').split('api.interceptors.response.use')[0]+'\n'+read('stores/outbox')+'\nuseOutbox'
const box=vm.runInContext(source,env)
;(async()=>{
  await box.submitTask({client_id:'test',content:'test',planned_at:'2027-01-01T09:00:00+01:00',plan_auto:true},[])
  if(!pending || request) throw Error('应先排队')
  auth.dept=2; storage.dept='2'; env.navigator.onLine=true
  await box.syncEntry(pending)
  console.log('入队车间 1，恢复网络时车间 2，实际请求头',request.headers['X-Department'])
  if(String(request.headers['X-Department'])!=='1') process.exitCode=1
})().catch(err=>{console.error(err);process.exitCode=2})
