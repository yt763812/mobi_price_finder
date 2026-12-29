const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync('publication_webapp.html','utf8');
class Node{
 constructor(){this.value='';this.hidden=false;this.disabled=false;this.textContent='';this.children=[];this.style={};this.dataset={};}
 setAttribute(){}
 replaceChildren(...children){this.children=children}
 append(...children){this.children.push(...children)}
 add(n){this.children.push(n)}
}
const nodes=Object.fromEntries([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Node()]));
nodes.progress.firstElementChild=new Node();
const pending=[],timers=[];
const ctx=vm.createContext({document:{getElementById:id=>nodes[id],querySelectorAll:()=>[],createElement:()=>new Node()},window:{},Option:Node,console,Date,setInterval:()=>0,setTimeout:fn=>{timers.push(fn);return timers.length-1},clearTimeout:id=>{if(id!=null)timers[id]=null}});
const code=fs.readFileSync('publication_webapp.js','utf8').replace('tg?.ready();tg?.expand();work(loadList).then(tick);','');
vm.runInContext(code,ctx);
ctx.stubApi=(action,data)=>new Promise(resolve=>pending.push({action,data,resolve}));
vm.runInContext('api=stubApi; tab="journal";',ctx);
const response=(search,match_count,rows=[])=>({batch_id:null,batches:[],states:{verified:99,queued:1},search,match_count,rows,page:50,can_cancel:false,active:null,queue_health:''});
const start=()=>vm.runInContext('loadJournal(true)',ctx);
(async()=>{
 const initial=start(); assert.equal(pending[0].data.search,'');pending.shift().resolve(response('',100));await initial;
 assert.equal(nodes.logPage.textContent,'1 / 2');assert.equal(nodes.logNext.disabled,false);
 // Search from the second page resets to zero; input stays enabled.
 vm.runInContext('offset=50',ctx);nodes.journalSearch.value='Huawei';nodes.journalSearch.oninput();
 assert.equal(vm.runInContext('offset',ctx),0);assert.equal(nodes.journalSearch.disabled,false);
 timers.at(-1)();assert.equal(pending[0].data.search,'Huawei');assert.equal(pending[0].data.offset,0);
 const old=pending.shift();
 nodes.journalSearch.value='iPhone';nodes.journalSearch.oninput();timers.at(-1)();
 const recent=pending.shift();recent.resolve(response('iPhone',1,[{id:7,product_id:'123',title:'iPhone 17',state:'verified',updated_at:Date.now()}]));
 await new Promise(setImmediate);assert.equal(nodes.journalCount.textContent,'Найдено: 1 / 100');assert.equal(nodes.logPage.textContent,'1 / 1');assert.equal(nodes.logNext.disabled,true);
 old.resolve(response('Huawei',80));await new Promise(setImmediate);assert.equal(nodes.journalCount.textContent,'Найдено: 1 / 100');
 nodes.journalSearch.value='';nodes.journalSearch.oninput();timers.at(-1)();pending.shift().resolve(response('',100));await new Promise(setImmediate);assert.equal(nodes.journalCount.textContent,'Найдено: 100 / 100');assert.equal(nodes.logNext.disabled,false);
 console.log('Journal UI: search, paging, clearing and stale-response protection OK');
})().catch(err=>{console.error(err);process.exitCode=1});
