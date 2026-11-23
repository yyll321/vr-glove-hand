import asyncio, base64, json, subprocess, time, urllib.request, uuid
from pathlib import Path
import websockets

root=Path(__file__).resolve().parents[1]
out=root/'Logs/PresenceResearch/site-qa'
out.mkdir(parents=True,exist_ok=True)
edge=Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe')
process=subprocess.Popen([str(edge),'--headless=new','--disable-gpu','--no-first-run','--remote-debugging-port=9229','--remote-allow-origins=*','--user-data-dir='+str(out/('browser-profile-'+uuid.uuid4().hex[:6])),'about:blank'],creationflags=subprocess.CREATE_NO_WINDOW,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
async def run():
    current=json.load(urllib.request.urlopen('http://127.0.0.1:8462/api/state',timeout=3))
    seed=json.loads((root/'ResearchSites/presence-lab/src/seed.json').read_text(encoding='utf8'))
    reset=urllib.request.Request('http://127.0.0.1:8462/api/state',data=json.dumps({'state':seed,'revision':current['revision']}).encode(),headers={'Content-Type':'application/json','Origin':'http://127.0.0.1:8462'},method='PUT')
    urllib.request.urlopen(reset,timeout=3).read()
    for _ in range(60):
        try:
            pages=json.load(urllib.request.urlopen('http://127.0.0.1:9229/json',timeout=1))
            page=next(p for p in pages if p['type']=='page')
            break
        except Exception: await asyncio.sleep(.3)
    else: raise RuntimeError('Headless browser unavailable')
    async with websockets.connect(page['webSocketDebuggerUrl'],max_size=20_000_000) as ws:
        seq=0; errors=[]; checks=[]
        async def cdp(method,params=None):
            nonlocal seq
            seq+=1; message_id=seq
            await ws.send(json.dumps({'id':message_id,'method':method,'params':params or {}}))
            while True:
                data=json.loads(await asyncio.wait_for(ws.recv(),15))
                if data.get('method')=='Runtime.exceptionThrown': errors.append(data['params']['exceptionDetails'].get('text','JS exception'))
                if data.get('id')==message_id:
                    if 'error' in data: raise RuntimeError(data['error'])
                    return data.get('result',{})
        async def js(expression):
            if 'await ' in expression: expression='(async()=>('+expression+'))()'
            r=await cdp('Runtime.evaluate',{'expression':expression,'returnByValue':True,'awaitPromise':True})
            if 'exceptionDetails' in r: raise RuntimeError(r['exceptionDetails'])
            return r.get('result',{}).get('value')
        async def check(label,expression):
            if not await js(expression):
                print('FAILED',label,'errors:',errors,'page:',await js('document.body.innerText.slice(0,1800)'),flush=True)
                raise AssertionError(label)
            checks.append(label)
        async def settle(): await asyncio.sleep(.35)
        await cdp('Runtime.enable');await cdp('Page.enable')
        await cdp('Emulation.setDeviceMetricsOverride',{'width':1440,'height':1000,'deviceScaleFactor':1,'mobile':False})
        await cdp('Page.navigate',{'url':'http://127.0.0.1:8462/'})
        for _ in range(60):
            if await js('typeof ready!=="undefined" && ready'): break
            await asyncio.sleep(.2)
        await check('21 papers rendered','document.querySelectorAll("tbody tr").length===21')
        shot=await cdp('Page.captureScreenshot',{'format':'png','captureBeyondViewport':False});(out/'desktop.png').write_bytes(base64.b64decode(shot['data']))
        await js('document.querySelectorAll("[data-compare]")[0].click();document.querySelectorAll("[data-compare]")[1].click();document.querySelector("#goCompare").click()')
        await check('Comparison has two papers','document.querySelectorAll(".compare-table thead th").length===3')
        await js('setTab("library");document.querySelector("[data-star]").click()');await settle()
        await check('Favorite persists in cloud','(await (await fetch("/api/state")).json()).state.papers.some(p=>p.favorite)')
        await js('document.querySelector("[data-paper]").click();document.querySelector("#notes").value="中文测试 <img src=x onerror=alert(1)>";document.querySelector("#saveNotes").click()');await settle()
        await check('Notes saved','(await (await fetch("/api/state")).json()).state.papers.some(p=>p.notes.includes("中文测试"))')
        await js('document.querySelector("#saveView").click();document.querySelector("#viewForm input").value="水下重点";document.querySelector("#viewForm").requestSubmit()');await settle()
        await check('Saved filter usable','document.querySelector("[data-view]").textContent.includes("水下重点")')
        await js('filters.minIF="20";library()');await check('JIF filter excludes unknown values','filtered().length>0 && filtered().every(p=>p.jif>=20&&p.jifYear)')
        await js('filters.minIF="";filters.q="this-title-does-not-exist";library()');await check('No result empty state','document.querySelector(".empty").textContent.includes("没有符合")')
        await js('filters.q="";library();document.querySelector("#add").click();document.querySelector("[name=title]").value="QA new paper";document.querySelector("[name=topics]").value="新主题";document.querySelector("#paperForm").requestSubmit()');await settle()
        await check('Add paper and facet','state.papers.length===22&&state.facets.topics.includes("新主题")')
        for tab in ['roadmap','verify','queue','log']:
            await js('setTab('+json.dumps(tab)+')');await check(tab+' renders','document.querySelector("#content").textContent.length>100')
        await js('setTab("queue");document.querySelector("[data-queue]").click()');await settle()
        await check('Search completion saved','(await (await fetch("/api/state")).json()).state.queue[0].done===true')
        await js('setTab("log");document.querySelector("#newLog").click();document.querySelector("#logForm [name=title]").value="QA追加测试";document.querySelector("#logForm").requestSubmit()');await settle()
        await check('Log append saved','(await (await fetch("/api/state")).json()).state.log.length===2')
        await cdp('Page.reload');await settle()
        await check('Reload retains added paper and note','state.papers.length===22&&state.papers.some(p=>p.notes.includes("中文测试"))')
        await js('setTab("library");document.querySelector("[data-paper]").click()')
        await check('HTML in notes is escaped','!document.querySelector("#dialogBody img")')
        await js('document.querySelector("#dialog").close()')
        await cdp('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        await check('Mobile main does not overflow','document.documentElement.scrollWidth<=window.innerWidth+1')
        shot=await cdp('Page.captureScreenshot',{'format':'png','captureBeyondViewport':False});(out/'mobile.png').write_bytes(base64.b64decode(shot['data']))
        await check('No runtime exceptions','true')
        if errors: raise RuntimeError(errors)
        (out/'results.json').write_text(json.dumps({'checks':checks,'count':len(checks),'runtimeErrors':errors,'scope':'Local browser + actual Worker using in-memory D1 adapter, not hosted D1'},ensure_ascii=False,indent=2),encoding='utf8')
        print('PASS',len(checks),'browser checks; screenshots:',out)
try: asyncio.run(run())
finally: process.terminate()
