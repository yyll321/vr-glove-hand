async function start(){
  const zipped=bytes($("dataset").textContent.trim());
  const data=await new Response(new Blob([zipped]).stream().pipeThrough(new DecompressionStream("gzip"))).json();
  $("dataset").remove();
  const {clips,drives,kt}=data;
  const local=location.protocol==="http:" && location.hostname==="127.0.0.1";
  let key="wave",clip=clips.wave,index=192,playing=true,repeat=true,solo=null,hover=null;
  let dirty=true,editing=false,targets=null,saved=null,pending=0,gesture=null,presetLoop=true;
  let stream=null;
  let then=performance.now(),cursor=clip.rows[index][0];
  const refresh=()=>{dirty=true};
  const renderHand=createHand(data,colors,refresh);
  const rows=[],sliders=[],fields=[];
  $("message").hidden=true;
  let timeout;
  function message(value){
    clearTimeout(timeout);
    $("message").textContent=value;$("message").hidden=false;
    timeout=setTimeout(()=>$("message").hidden=true,3600);
  }
  const currentHelp="电流按每路输出力矩的绝对值除以 "+kt+" 牛米每安换算，单位为毫安。六路合计表示六个等效电流幅值之和，不代表电源总线读数。所有电流均来自仿真，未接入实机传感器。";
  $("drawHelp").textContent="在曲线图上横向画一笔或逐点调节，也可以用下方数字框和滑块微调。角度范围为 0 至 90 度，仿真按模型行程限位。"+
    (local?"点击“执行仿真”可从张开姿态运行新手势，查看对应角度和电流。发生自碰撞时只回放接触前的有效片段。":"离线版提供手势运动预览，未进行碰撞检查。用项目工具目录中的工作台启动脚本打开本机版，可执行新手势并计算电流。");
  $("run").textContent=local?"执行仿真":"预览动作";
  $("glove").hidden=$("gloveHelp").hidden=!local;
  const help=()=>{$("currentHelp").textContent=currentHelp+(clip.source?" 当前负载数据来自"+clip.source+"。":"");$("about").showModal()};
  $("source").onclick=$("help").onclick=help;
  $("dismiss").onclick=()=>$("about").close();
  $("about").onclick=e=>{if(e.target===$("about")&&e.clientX<$("about").getBoundingClientRect().left)$("about").close()};
  $("full").onclick=()=>{(document.fullscreenElement?document.exitFullscreen():document.documentElement.requestFullscreen())
    .catch(()=>message("当前窗口无法进入全屏"))};
  document.onfullscreenchange=()=>{
    const title=document.fullscreenElement?"退出全屏":"全屏显示";
    $("full").title=title;$("full").setAttribute("aria-label",title);
    $("full").innerHTML=icon(document.fullscreenElement?"shrink":"full");refresh();
  };
  function range(el,value,max){
    el.value=value;el.style.setProperty("--pct",100*value/Math.max(1,max)+"%");
  }
  function select(i){solo=solo===i?null:i;refresh()}
  $("clear").onclick=()=>select(null);
  for(const [i,name] of names.entries()){
    const btn=document.createElement("button");
    btn.className="line";btn.style.setProperty("--line",colors[i]);
    btn.innerHTML="<span><i></i>"+name+"</span><span></span><span></span><span class='amp'><span><em></em></span><b></b></span>";
    btn.title="单独查看"+name+"电流，再次点击恢复全部";
    btn.onclick=()=>select(i);
    $("channels").append(btn);rows.push(btn);
    const label=document.createElement("label");
    label.style.setProperty("--line",colors[i]);
    label.innerHTML=name+'<input type="number" step="0.1" min="0" max="90" aria-label="'+name+'目标角度">'+
      '<input type="range" step="0.1" min="0" max="90" aria-label="'+name+'滑块">';
    $("numbers").append(label);
    const [field,slider]=label.querySelectorAll("input");fields.push(field);sliders.push(slider);
    slider.oninput=()=>{targets[i]=+slider.value;syncEditor()};
    field.oninput=()=>{
      if(Number.isFinite(field.valueAsNumber)){
        targets[i]=clamp(field.valueAsNumber,0,90);
        range(slider,targets[i],90);refresh();
      }
    };
    field.onchange=syncEditor;
  }

  function syncEditor(){
    targets=targets.map(x=>Math.round(clamp(x,0,90)*10)/10);
    targets.forEach((angle,i)=>{fields[i].value=angle;range(sliders[i],angle,90)});
    refresh();
  }
  function setPlaying(state){
    playing=state;then=performance.now();
    $("play").innerHTML=icon(playing?"pause":"play");
    $("play").title=playing?"暂停":"播放";
    $("play").setAttribute("aria-label",$("play").title);
    refresh();
  }
  function move(i){
    index=clamp(i,0,clip.rows.length-1);cursor=clip.rows[index][0];refresh();
  }
  function setRepeat(on){
    repeat=on;$("repeat").classList.toggle("active",on);$("repeat").setAttribute("aria-pressed",on);
  }
  function switchTo(id,at=0,autoplay=true){
    $("message").hidden=true;
    key=id;clip=clips[id];solo=hover=null;
    setRepeat(key==="user"?false:presetLoop);
    $("repeat").disabled=!!clip.stopped;
    $("motion").textContent=clip.drive!==undefined?"负载测试":clip.title;
    $("time").max=clip.rows.length-1;
    $("duration").textContent=clip.rows.at(-1)[0].toFixed(2);
    $("hint").textContent=clip.drive!==undefined?clip.title:clip.stopped?"检测到自碰撞，仅显示接触前的动作":
      clip.preview?"离线预览，未检查碰撞":clip.radius?"目标转角 "+clip.target+"°":"";
    for(const b of $("presets").children){
      const active=b.id==="load"?clip.drive!==undefined:id===b.dataset.key;
      b.classList.toggle("active",active);b.setAttribute("aria-pressed",active);
    }
    for(const b of $("trials").children)b.classList.toggle("active",id===b.dataset.key);
    move(at);setPlaying(autoplay);
  }
  function menu(open){
    $("trials").hidden=!open;
    $("load").setAttribute("aria-expanded",String(open));
  }
  for(const [id,info] of Object.entries(clips)){
    if(info.drive===undefined)continue;
    const btn=document.createElement("button");btn.textContent=info.title;btn.dataset.key=id;
    $("trials").append(btn);
  }
  $("load").onclick=()=>menu($("trials").hidden);
  document.addEventListener("click",e=>{
    if(!e.target.closest("#load"))menu(false);
    const b=e.target.closest("button[data-key]");
    if(b){
      if(stream)finishStream(false);
      switchTo(b.dataset.key);
    }
  });
  function togglePlay(){
    if(editing||stream)return;
    if(index===clip.rows.length-1)move(0);
    setPlaying(!playing);
  }
  $("play").onclick=togglePlay;
  $("repeat").onclick=()=>{
    setRepeat(!repeat);if(key!=="user")presetLoop=repeat;
  };
  $("time").oninput=()=>{setPlaying(false);move(+$("time").value)};
  $("ahead").onclick=()=>{
    $("ahead").setAttribute("aria-pressed",$("ahead").getAttribute("aria-pressed")!=="true");refresh();
  };
  function edit(open){
    menu(false);
    if(open===editing)return;
    editing=open;pending++;gesture=null;hover=null;solo=null;
    if(open){
      saved={playing,key,index,goal:clip.requested||clip.rows[index].slice(12,18)};
      setPlaying(false);targets=saved.goal.slice();syncEditor();
    }else{
      switchTo(saved.key,saved.index,saved.playing);
      targets=null;
    }
    $("run").disabled=false;
    $("edit").classList.toggle("active",open);
    $("edit").innerHTML=icon(open?"close":"draw")+"<span>"+(open?"返回回放":"绘制手势")+"</span>";
    $("editor").hidden=$("nudge").hidden=$("drawTip").hidden=!open;
    $("player").hidden=$("actions").hidden=open;
    $("chartTitle").textContent=open&&!clip.preview?"原动作电流":"电流趋势";
    $("poseKey").children[0].innerHTML="<u></u>"+(open?"手绘目标":"实际角度");
    $("poseKey").children[1].innerHTML='<u class="target"></u>'+(open?"原姿态":"目标角度");
    $("ahead").hidden=open;
    refresh();
  }
  $("edit").onclick=()=>edit(!editing);
  $("openHand").onclick=()=>{targets.fill(0);syncEditor()};
  $("restore").onclick=()=>{targets=saved.goal.slice();syncEditor()};
  function nudge(amount){
    targets=targets.map((a,i)=>solo===null||solo===i?a+amount:a);
    syncEditor();
  }
  $("increase").onclick=()=>nudge(5);
  $("decrease").onclick=()=>nudge(-5);
  function poseRow(values){
    const f=[0,...[0,1,1,2,2,3,3,4,4,5,5].map(i=>values[i]),...values,...Array(13).fill(0)];
    return f;
  }
  function finishStream(review){
    const {controller,previous,rows}=stream;
    stream=null;controller.abort();
    $("glove").classList.remove("active");
    $("glove").lastElementChild.textContent="手套跟随";
    $("live").hidden=true;$("player").hidden=$("ahead").hidden=$("edit").hidden=false;
    $("angles").style.cursor="";
    if(review&&rows.length>1){
      const origin=rows[0][0];
      clips.take={title:"手套回放",phases:[[0,"自由跟随"]],rows:rows.map(r=>[+(r[0]-origin).toFixed(3),...r.slice(1)])};
      switchTo("take",rows.length-1,false);
    }else switchTo(previous.key,previous.index,previous.playing);
  }
  function onGlove(value){
    if(value.error)throw Error(value.error);
    const {rows}=stream;
    if(value.rows?.length){
      if(stream.state!=="online")rows.length=0;
      rows.push(...value.rows);
      if(rows.length>801)rows.splice(0,rows.length-801);
    }
    stream.state=value.state;
    $("review").disabled=rows.length<2;
    $("signal").textContent=stream.state==="lost"?"信号中断，画面已冻结":stream.state==="online"?
      "右手套跟随 · 仿真等效电流":"等待右手套数据，请打开本机手套驱动";
    refresh();
  }
  async function startStream(){
    menu(false);
    if(editing)edit(false);
    const controller=new AbortController();
    stream={controller,previous:{key,index,playing},rows:[],state:"waiting"};
    clips.glove={title:"手套跟随",timeSpan:8,rows:[poseRow(Array(6).fill(0))],phases:[[0,"跟随"]]};
    switchTo("glove",0,false);
    $("glove").classList.add("active");
    $("glove").lastElementChild.textContent="结束跟随";
    $("live").hidden=false;$("player").hidden=$("ahead").hidden=$("edit").hidden=true;
    $("angles").style.cursor="default";
    onGlove({state:"waiting"});
    try{
      const res=await fetch("/glove",{method:"POST",headers:{"Content-Type":"application/json"},
        body:"{}",signal:controller.signal});
      if(!res.ok)throw Error();
      const reader=res.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer="";
      while(!controller.signal.aborted){
        const {value,done}=await reader.read();
        if(controller.signal.aborted)return;
        if(done)throw Error();
        const parts=(buffer+value).split("\n");buffer=parts.pop();
        for(const line of parts)if(line)onGlove(JSON.parse(line));
      }
    }catch(err){
      if(controller.signal.aborted)return;
      finishStream(true);
      message(/[\u4e00-\u9fff]/.test(err.message)?err.message:"无法读取右手套数据，请检查本机仿真服务");
    }
  }
  $("glove").onclick=()=>stream?finishStream(false):startStream();
  $("review").onclick=()=>finishStream(true);
  function preview(goal){
    const frames=Array.from({length:251},(_,i)=>{
      const u=Math.min(1,i/125),r=poseRow(goal.map(a=>a*u*u*(3-2*u)));
      r[0]=i/100;return r;
    });
    return {title:"手势预览",preview:true,requested:goal.slice(),rows:frames,phases:[[0,"运动预览"],[125,"保持"]]};
  }
  $("run").onclick=async()=>{
    const token=++pending;
    $("run").disabled=true;
    const request=targets.slice();
    try{
      let trial;
      if(local){
        const res=await fetch("/gesture",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(request)});
        if(!res.ok)throw Error();
        trial=await res.json();
      }else trial=preview(targets);
      if(token!==pending||request.some((v,i)=>v!==targets[i]))return;
      trial.requested=request;
      clips.user=trial;
      edit(false);switchTo("user");
      if(trial.stopped)message("该手势会发生自碰撞，已在接触前截停");
    }catch{
      if(token===pending)message("未能计算新手势，请确认本机仿真服务仍在运行");
    }finally{if(token===pending)$("run").disabled=false}
  };

  function curvePoint(e){
    const rect=$("angles").getBoundingClientRect(),{top,bottom,left,right}=layout($("angles"),true);
    return [clamp((e.clientX-rect.left-left)*5/(right-left),0,5),clamp((rect.top+bottom-e.clientY)*90/(bottom-top),0,90)];
  }
  const angles=$("angles");
  angles.onpointerdown=e=>{
    if(e.button!==0||$("run").disabled||stream)return;
    if(!editing)edit(true);
    const point=curvePoint(e);
    gesture={point,original:targets.slice(),id:e.pointerId};angles.setPointerCapture(e.pointerId);
    targets[Math.round(point[0])]=point[1];syncEditor();
  };
  angles.onpointermove=e=>{
    if(!gesture||gesture.id!==e.pointerId)return;
    const [x,y]=curvePoint(e),[a,b]=gesture.point;
    for(let i=0;i<6;i++){
      if(a!==x && (i-a)*(i-x)<=0)targets[i]=b+(y-b)*(i-a)/(x-a);
    }
    if(Math.abs(x-Math.round(x))<.45)targets[Math.round(x)]=y;
    gesture.point=[x,y];syncEditor();
  };
  angles.onpointercancel=()=>{if(gesture){targets=gesture.original;syncEditor()}gesture=null};
  angles.onlostpointercapture=()=>{gesture=null};
  angles.onkeydown=e=>{if(e.key==="Enter"&&!editing&&!stream)edit(true)};
  function rowAt(time){
    let lo=0,hi=clip.rows.length-1;
    while(lo<hi){
      const mid=(lo+hi+1)>>1;
      if(clip.rows[mid][0]<=time)lo=mid;else hi=mid-1;
    }
    return lo;
  }
  const chart=$("chart");
  function seek(e){
    if(editing||clip.preview||stream)return;
    const {left,right}=layout(chart,false);
    const pct=(e.clientX-chart.getBoundingClientRect().left-left)/(right-left);
    hover=rowAt(clamp(pct,0,1)*clip.rows.at(-1)[0]);
    if(chart.hasPointerCapture(e.pointerId))move(hover);
    refresh();
  }
  chart.onpointermove=seek;
  chart.onpointerdown=e=>{if(!editing&&!stream){chart.setPointerCapture(e.pointerId);setPlaying(false);seek(e)}};
  chart.onpointerleave=chart.onlostpointercapture=()=>{hover=null;refresh()};
  document.addEventListener("keydown",e=>{
    if($("about").open)return;
    if(e.key==="Escape"){
      if(!$("trials").hidden)menu(false);
      else if(gesture)angles.onpointercancel();
      else if(editing)edit(false);
    }
    if(editing||stream||e.target.closest("input,select"))return;
    if(e.code==="Space"&&e.target.closest("button:focus-visible"))return;
    if(e.code==="Space"){e.preventDefault();togglePlay()}
    if(e.key==="ArrowRight"||e.key==="ArrowLeft"){e.preventDefault();setPlaying(false);move(index+(e.key==="ArrowRight"?1:-1))}
  });
  $("download").onclick=()=>{
    if(editing||clip.preview||stream)return;
    const header=["动作","时间（秒）","阶段",...names.map(s=>s+"目标角（度）"),...names.map(s=>s+"实际角（度）"),
      ...names.map(s=>s+"等效电流（毫安）"),"六路合计（毫安）"];
    if(clip.drive!==undefined)header.push("指尖载荷（牛）","位置增益（牛米每弧度）");
    if(clip.radius)header.push("物体相对转角（度）","拇指接触力（牛）","食指接触力（牛）");
    const lines=clip.rows.map((r,i)=>{
      const row=[clip.title,r[0],phaseAt(i),...r.slice(12,18),...drives.map(j=>r[j+1]),...r.slice(18,24),sum(r).toFixed(5)];
      if(clip.drive!==undefined)row.push(r[29],clip.gain);
      if(clip.radius)row.push((r[25]-clip.startAngle).toFixed(4),r[27],r[28]);
      return row.join(",");
    });
    const blob=new Blob(["\ufeff"+header.join(",")+"\r\n"+lines.join("\r\n")],{type:"text/csv;charset=utf-8"});
    const link=document.createElement("a");link.href=URL.createObjectURL(blob);
    link.download="灵巧手-"+clip.title+"-仿真数据.csv";link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),2000);
  };

  function phaseAt(i){return clip.phases.findLast(p=>p[0]<=i)[1]}
  function sum(r){return r.slice(18,24).reduce((a,b)=>a+b,0)}
  function metric(letter,title,val,unit){
    $("metric"+letter).textContent=title;$("val"+letter).textContent=val;$("unit"+letter).textContent=unit;
  }
  function degrees(n){return (Math.abs(n)<.05?0:n).toFixed(1)+"°"}
  function render(){
    dirty=false;
    const waiting=stream&&stream.rows.length<2;
    if(stream&&!waiting){
      // Use time relative to the start of the visible buffer, just as in a saved replay.
      const origin=stream.rows[0][0];
      clip.rows=stream.rows.map(r=>[r[0]-origin,...r.slice(1)]);
      index=clip.rows.length-1;
    }
    const row=clip.rows[index], t=row[0],end=clip.rows.at(-1)[0];
    const actual=drives.map(j=>row[j+1]), goal=editing?targets:row.slice(12,18);
    const ahead=!editing&&$("ahead").getAttribute("aria-pressed")==="true"&&t+1<=end;
    $("ahead").classList.toggle("unavailable",t+1>end);
    const future=ahead?drives.map(j=>clip.rows[rowAt(t+1)][j+1]):null;
    const gap=renderHand(editing?poseRow(targets):row,clip,editing||waiting?"edit":key,solo);
    $("angles").style.visibility=waiting?"hidden":"visible";$("awaitHand").hidden=!waiting;
    $("readouts").hidden=!!waiting;
    if(!waiting)poseChart(actual,goal,future,solo,editing);
    if(!editing&&clip.radius){
      metric("A",key==="pen"?"笔杆转角":"瓶盖转角",(row[25]-clip.startAngle).toFixed(1),"度");
      metric("B","双指夹持力",((row[27]+row[28])/2).toFixed(2),"牛");
    }else{
      metric("A","拇食指间距",gap.toFixed(1),"毫米");
      if(!editing&&clip.drive!==undefined)metric("B","指尖载荷",row[29].toFixed(1),"牛");
      else metric("B","平均屈曲角",((editing?targets:actual).slice(1).reduce((a,b)=>a+b,0)/5).toFixed(1),"度");
    }
    $("mode").classList.toggle("stopped",!playing);
    $("mode").lastElementChild.textContent=editing?"手势编辑":clip.preview?"动作预览":playing?"仿真回放":"回放暂停";
    if(stream){
      $("mode").classList.toggle("stopped",stream.state!=="online");
      $("mode").lastElementChild.textContent=stream.state==="lost"?"信号中断":waiting?"等待手套":"手套在线";
    }
    $("motion").textContent=editing?"手势编辑":clip.drive!==undefined?"负载测试":clip.title;
    $("phase").textContent=editing?"姿态预览":phaseAt(index);
    $("elapsed").textContent=t.toFixed(2);
    range($("time"),index,clip.rows.length-1);
    const noCurrent=!!(clip.preview||waiting);
    $("download").disabled=noCurrent||editing||!!stream;
    $("empty").hidden=!noCurrent;chart.hidden=noCurrent;
    if(noCurrent){
      $("tooltip").hidden=true;
      $("empty").textContent=waiting?"等待手套输入":"当前为姿态预览。用本机启动脚本运行手势可计算电流。";
    }
    const max=noCurrent?1:currentChart(clip,row,solo,hover);
    const maxBar=solo===null||noCurrent?max:scaleAll(clip);
    $("sumLabel").textContent=solo===null?"六路合计":names[solo];
    $("total").textContent=noCurrent?"—":(solo===null?sum(row):row[18+solo]).toFixed(1);
    $("clear").textContent=solo===null?"驱动关节":"显示全部";
    $("columns").children[1].textContent=editing?"原角度":"目标角";
    $("columns").children[2].textContent=editing?"新目标":clip.preview?"预览角":"实际角";
    $("columns").children[3].textContent=(editing?"原电流":"电流")+"（毫安）";
    $("nudgeLabel").textContent=solo===null?"六路联调":names[solo];
    for(const [i,btn] of rows.entries()){
      const I=row[18+i];
      btn.classList.toggle("solo",i===solo);btn.setAttribute("aria-pressed",i===solo);
      btn.children[1].textContent=waiting?"—":degrees(editing?actual[i]:goal[i]);
      btn.children[2].textContent=waiting?"—":degrees(editing?goal[i]:actual[i]);
      btn.querySelector("b").textContent=noCurrent?"—":I.toFixed(1);
      btn.querySelector("em").style.width=noCurrent?"0%":Math.min(100,100*I/maxBar)+"%";
    }
  }
  const maxima=new WeakMap();
  function scaleAll(c){
    if(c===clips.glove||!maxima.has(c))maxima.set(c,currentScale(c,null));
    return maxima.get(c);
  }
  function advance(now){
    if(playing&&!document.hidden){
      const tmax=clip.rows.at(-1)[0];
      cursor+=Math.max(0,Math.min(.2,(now-then)/1000))*Number($("speed").value);
      if(cursor>=tmax){
        if(repeat)cursor%=tmax;
        else{cursor=tmax;setPlaying(false)}
      }
      const next=rowAt(cursor);
      if(index!==next){index=next;refresh()}
    }
    then=now;
    if(dirty)render();
    requestAnimationFrame(advance);
  }
  const resize=new ResizeObserver(refresh);
  for(const el of [$("stage"),$("posePlot"),$("chart").parentElement])resize.observe(el);
  switchTo("wave",index,!matchMedia("(prefers-reduced-motion: reduce)").matches);
  render();document.body.dataset.ready="true";
  requestAnimationFrame(advance);
}
start().catch(error=>{
  console.error(error);$("message").hidden=false;
  $("message").textContent="工作台载入失败，请使用最新版浏览器并开启图形加速。";
});
