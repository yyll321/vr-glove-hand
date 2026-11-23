import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import http from 'node:http';
import worker from '../dist/server/index.js';
class TestD1 {
 row=null;
 prepare(sql) {const db=this;return {args:[],bind(...args){this.args=args;return this},async run(){const a=this.args;if(sql.startsWith('INSERT')){if(!db.row)db.row={payload:a[1],revision:0,updated_at:a[2]};return {meta:{changes:1}}}if(sql.startsWith('UPDATE')){if(db.row&&db.row.revision===a[3]){db.row={payload:a[0],revision:db.row.revision+1,updated_at:a[1]};return {meta:{changes:1}}}return {meta:{changes:0}}}throw Error('Unexpected SQL: '+sql)},async first(){return db.row}}}
}
const env={DB:new TestD1()}, origin='http://127.0.0.1:8462';let assertions=0;
const request=(path,options={})=>worker.fetch(new Request(origin+path,options),env);
let r=await request('/api/state');assert.equal(r.status,200);assertions++;
const original=await r.json();assert.equal(original.state.papers.length,21);assertions++;
assert.ok(original.state.papers.every(p=>p.year>=2022&&p.year<=2026&&p.url.startsWith('https://')));assertions++;
assert.equal(new Set(original.state.papers.map(p=>p.id)).size,21);assertions++;
const snapshot=structuredClone(original.state);snapshot.papers[0].notes='<img src=x onerror=alert(1)> 中文笔记';snapshot.papers[0].favorite=true;
const put=(state,rev=0,requestOrigin=origin)=>request('/api/state',{method:'PUT',headers:{'content-type':'application/json',origin:requestOrigin},body:JSON.stringify({state,revision:rev})});
r=await put(snapshot);assert.equal(r.status,200);assert.equal((await r.json()).revision,1);assertions+=2;
r=await request('/api/state');const saved=await r.json();assert.equal(saved.state.papers[0].notes,snapshot.papers[0].notes);assert.equal(saved.state.papers[0].favorite,true);assertions+=2;
assert.equal((await put(snapshot,0)).status,409);assertions++;
assert.equal((await put(snapshot,1,'https://foreign.example')).status,403);assertions++;
assert.equal((await put({schemaVersion:1,papers:[{title:'invalid'}]},1)).status,400);assertions++;
assert.equal((await request('/missing')).status,404);assertions++;
assert.equal((await request('/api/state',{method:'DELETE'})).status,405);assertions++;
assert.equal((await worker.fetch(new Request(origin+'/api/state'),{})).status,503);assertions++;
const html=await (await request('/')).text();assert.ok(html.includes('深境'));assert.ok(!html.includes('/* APP_SCRIPT */'));assert.ok(!html.includes('/* APP_STYLE */'));assertions+=3;
assert.ok(readFileSync('drizzle/0000_research_state.sql','utf8').includes('CREATE TABLE'));assertions++;
console.log(`PASS ${assertions} API/data assertions (test D1 adapter; live D1 verified at deployment).`);
if(process.argv.includes('--serve')){
 env.DB.row=null;
 http.createServer(async(req,res)=>{try{const parts=[];for await(const c of req)parts.push(c);const body=Buffer.concat(parts);const response=await worker.fetch(new Request(origin+req.url,{method:req.method,headers:req.headers,...(body.length?{body}:{} )}),env);res.writeHead(response.status,Object.fromEntries(response.headers));res.end(Buffer.from(await response.arrayBuffer()))}catch(e){res.writeHead(500);res.end(String(e))}}).listen(8462,'127.0.0.1',()=>console.log('Local QA server http://127.0.0.1:8462'));
}
