// The Site is owner-private. Sites authentication protects both page and API.
// Bundled HTML and seed are injected by scripts/build.mjs.
const PAGE = __PAGE__;
const SEED = __SEED__;
const json = (data, status = 200) => new Response(JSON.stringify(data), {status, headers:{'content-type':'application/json; charset=utf-8','cache-control':'no-store','x-content-type-options':'nosniff'}});
function valid(state) {
  return state && state.schemaVersion === 1 && Array.isArray(state.papers) && state.papers.length <= 5000 && state.papers.every(p => p && typeof p.id === 'string' && typeof p.title === 'string' && p.title.length > 0 && p.title.length < 1000 && Number.isInteger(p.year) && p.year >= 1900 && p.year <= 2100 && Array.isArray(p.topics) && Array.isArray(p.methods) && Array.isArray(p.scenarios)) && new Set(state.papers.map(p=>p.id)).size===state.papers.length && Array.isArray(state.queue) && Array.isArray(state.log) && Array.isArray(state.views) && state.facets && ['topics','methods','scenarios'].every(k=>Array.isArray(state.facets[k]) && state.facets[k].every(v=>typeof v==='string'));
}
export default {
 async fetch(request, env) {
  const url = new URL(request.url);
  if(url.pathname === '/api/state') {
   if(!env.DB) return json({error:'云端数据库未配置'},503);
   if(request.method === 'GET') {
    await env.DB.prepare('INSERT OR IGNORE INTO research_state (id,payload,revision,updated_at) VALUES (?,?,0,?)').bind('main',JSON.stringify(SEED),new Date().toISOString()).run();
    const row=await env.DB.prepare('SELECT payload,revision,updated_at FROM research_state WHERE id=?').bind('main').first();
    return json({state:JSON.parse(row.payload),revision:row.revision,updatedAt:row.updated_at});
   }
   if(request.method === 'PUT') {
    if(request.headers.get('origin')!==url.origin) return json({error:'请求来源无效'},403);
    const text=await request.text();if(text.length>2500000)return json({error:'备份超过2.5 MB，请分批整理'},413);
    let body;try{body=JSON.parse(text)}catch{return json({error:'JSON格式错误'},400)}
    if(!valid(body.state)||!Number.isInteger(body.revision))return json({error:'数据结构不符合要求'},400);
    const result=await env.DB.prepare('UPDATE research_state SET payload=?,revision=revision+1,updated_at=? WHERE id=? AND revision=?').bind(JSON.stringify(body.state),new Date().toISOString(),'main',body.revision).run();
    if(!result.meta.changes)return json({error:'另一窗口更新了数据。请导出本机备份，刷新后合并导入。'},409);
    return json({revision:body.revision+1});
   }
   return json({error:'不支持的请求'},405);
  }
  if(url.pathname==='/health')return json({ok:true,service:'subsea-presence-lab'});
  if(url.pathname!=='/' && url.pathname!=='/index.html')return new Response('Not found',{status:404});
  return new Response(PAGE,{headers:{'content-type':'text/html; charset=utf-8','cache-control':'no-store','x-content-type-options':'nosniff','referrer-policy':'strict-origin-when-cross-origin','content-security-policy':"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'"}});
 }
};
