const $=id=>document.getElementById(id);
const colors=["#4672f5","#8059e9","#06acaa","#f39932","#e96380","#2da3ed"];
const names=["拇指对掌","拇指屈曲","食指","中指","无名指","小指"];
const paths={
  help:"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9 9a3 3 0 1 1 5 2.24c-1.2 1-2 1.15-2 2.76M12 17h.01",
  download:"M12 3v12m-5-5 5 5 5-5M4 15v4a1.5 1.5 0 0 0 1.5 1.5h13A1.5 1.5 0 0 0 20 19v-4",
  full:"M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6",
  shrink:"M3 9h6V3m6 0v6h6m0 6h-6v6m-6 0v-6H3",
  cube:"m12 2 9 5v10l-9 5-9-5V7zM3 7l9 5 9-5m-9 5v10M7.5 4.5l9 5",
  measure:"M2 9V4h5M17 4h5v5m0 6v5h-5M7 20H2v-5m4-3h12m-9-3-3 3 3 3m6-6 3 3-3 3",
  reset:"M3.5 11a8.5 8.5 0 1 1 2 7M3 4v7h7",
  plus:"M5 12h14M12 5v14",minus:"M5 12h14",close:"M5 5l14 14m0-14L5 19",
  play:"M6 3.8 20 12 6 20.2z",pause:"M6.5 4h3v16h-3zM15 4h3v16h-3z",
  repeat:"M16 2l3 3-3 3M3 11V9a4 4 0 0 1 4-4h12M8 22l-3-3 3-3m13-3v2a4 4 0 0 1-4 4H5",
  down:"m5 9 7 7 7-7",
  curve:"M4 18C11 18 9 6 14 6h4M5 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0M23 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0M3 12V5h9m-2 13h11v-6",
  draw:"m4 16 12-12q2-2 4 0t0 4L8 20l-6 2zM14 6l4 4M4 16l4 4m5 1h9",
  pulse:"M1 12h5l3.5-9 5 18 3.5-9h5",
  wave:"M6.5 13V5.8a1.5 1.5 0 0 1 3 0v5M9.5 6V3.5a1.5 1.5 0 0 1 3 0v7M12.5 6V5a1.5 1.5 0 0 1 3 0v6M15.5 8a1.5 1.5 0 0 1 3 0v7a7 7 0 0 1-12.8 4L2 13a1.6 1.6 0 0 1 2.7-1.7l1.8 2M21 4q2 2 1 5M4 3Q2 4 2 7",
  pinch:"M14 12c1.5-4 0-8-2-8-1.4 0-3 1-3 3s2 2 3 0c1-2 3-6 5-5 2 1 0 4 0 8l1-3c1-2 3-1 3 1l-1 8a7 7 0 0 1-12 4l-5-6c-1-2 1-4 3-2l3 2c1-2 1-4 0-6M5 4H2m3 0L4 2m1 2L4 6",
  axis:"M8 12V4a1.6 1.6 0 0 1 3.2 0v7q2-2 3.2 0 2-1.4 3 .5 3-1 3 2v2a6.5 6.5 0 0 1-11.6 4L4 14c-1.6-2 0-4 2-3l2 2m8-5 3-3 3 3m-3-3v5M5 3 2 6l3 3",
  pen:"M5 15 16.5 3.5q1.5-1.5 3 0l1 1q1.5 1.5 0 3L9 19l-6 2zM14.5 5.5l4 4M5 15l4 4m4 2a9 9 0 0 0 8-8m-3 3 3-3 1 4M3 10a9 9 0 0 1 7-7",
  cap:"M7 8h10v4H7zM9 12v2c0 1-3 1-3 3v4h12v-4c0-2-3-2-3-3v-2M3 7C1 2 19 0 21 6m0-3v4h-4M10 9v2m4-2v2",
  weight:"M8 8h8l4 12H4zM15 5a3 3 0 1 1-6 0 3 3 0 1 1 6 0m-3 6v6m-2-2 2 2 2-2"
};
function icon(name){
  const filled=name==="play"||name==="pause";
  return '<svg viewBox="0 0 24 24" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" aria-hidden="true" fill="'+(filled?"currentColor":"none")+'"><path d="'+paths[name]+'"/></svg>';
}
document.querySelectorAll("[data-icon]").forEach(el=>el.outerHTML=icon(el.dataset.icon));
const font=(size,bold=400)=>bold+" "+size+'px "Segoe UI","Microsoft YaHei UI",sans-serif';
function setup(c){
  const {width:w,height:h}=c.getBoundingClientRect(), scale=Math.min(2.5,devicePixelRatio||1);
  if(c.width!==Math.round(w*scale)||c.height!==Math.round(h*scale)){
    c.width=Math.round(w*scale);c.height=Math.round(h*scale);
  }
  const g=c.getContext("2d");
  g.setTransform(scale,0,0,scale,0,0);
  g.clearRect(0,0,w,h);
  g.textBaseline="middle";
  return {g,w,h};
}
function line(g,x1,y1,x2,y2,color,width=1){
  g.strokeStyle=color;g.lineWidth=width;
  g.beginPath();g.moveTo(x1,y1);g.lineTo(x2,y2);g.stroke();
}
function circle(g,x,y,r,fill,stroke="transparent",width=0){
  g.beginPath();g.arc(x,y,r,0,Math.PI*2);g.fillStyle=fill;g.fill();
  if(width){g.strokeStyle=stroke;g.lineWidth=width;g.stroke()}
}
function layout(c,pose) {
  const w=c.clientWidth,h=c.clientHeight;
  const left=pose? (w<430?31:39):38,right=w-(pose?(w<430?23:30):22);
  const top=pose?22:16,bottom=h-(pose?28:24);
  return {left,right,top,bottom,x:v=>left+v*(right-left),y:v=>bottom-v*(bottom-top)};
}
function axes(g,box,limit,steps,unit){
  const {left,right,y}=box;
  g.font=font(g.canvas.clientWidth>700?13:12);g.fillStyle="#647897";g.textAlign="right";
  for(let i=0;i<=steps;i++){
    const offset=y(i/steps);
    g.setLineDash(i?[3,4]:[]);
    line(g,left,offset,right,offset,"#e1e8f3");
    g.fillText(Math.round(limit*i/steps)+unit,left-9,offset);
  }
  g.setLineDash([]);
}
function poseChart(actual,goal,future,selected,drawing){
  const {g,w,h}=setup($("angles")), box=layout($("angles"),true);
  const {top,bottom,x,y}=box, size=w>680?14:w<430?11:13;
  axes(g,box,90,3,"°");
  for(let i=0;i<6;i++){
    const u=x(i/5);
    line(g,u,top,u,bottom,"#e4ebf6");
    circle(g,u,bottom,2.5,"#d5def0");
  }
  function curve(values,color,dash,width,area){
    const coords=values.map((v,i)=>[x(i/5),y(clamp(v,0,90)/90)]);
    const path=new Path2D();path.moveTo(...coords[0]);
    coords.slice(1).forEach(([u,v],i)=>{
      const [p,q]=coords[i],d=(u-p)*.43;
      path.bezierCurveTo(p+d,q,u-d,v,u,v);
    });
    if(area){
      const shade=g.createLinearGradient(0,top,0,bottom);
      shade.addColorStop(0,"#4a7bff40");shade.addColorStop(1,"#4a7bff04");
      const fill=new Path2D(path);fill.lineTo(x(1),bottom);fill.lineTo(x(0),bottom);fill.closePath();
      g.fillStyle=shade;g.fill(fill);
    }
    g.lineWidth=width;g.strokeStyle=color;g.setLineDash(dash);g.stroke(path);g.setLineDash([]);
  }
  if(future)curve(future,"#20b79d",[5,5],1.6,false);
  const primary=drawing?goal:actual;
  curve(drawing?actual:goal,"#8395b8",[2,4],1.5,false);
  curve(primary,"#3467f9",[],2.7,true);
  for(let i=0;i<6;i++){
    const u=x(i/5),v=y(clamp(primary[i],0,90)/90),color=colors[i];
    if(selected===i)circle(g,u,v,12,color+"33");
    circle(g,u,v,6.2,"white",color,2.6);
    circle(g,u,v,2.5,color);
    g.textAlign="center";
    g.font=font(size+1,600);
    const value=(Math.abs(primary[i])<.05?0:primary[i]).toFixed(1)+"°";
    g.lineWidth=4;g.lineJoin="round";g.strokeStyle="#ffffffee";
    g.strokeText(value,u,v-17);g.fillStyle="#1e3252";g.fillText(value,u,v-17);
    const label=w<410?["对掌","拇指屈曲","食指","中指","无名指","小指"][i]:names[i];
    g.font=font(size,500);
    const width=g.measureText(label).width;
    circle(g,u-width/2-5,h-10,3.6,color);
    g.fillStyle="#415572";g.fillText(label,u+3,h-10);
  }
}

function currentScale(clip,solo){
  const peak=Math.max(...clip.rows.map(row=>solo===null?Math.max(...row.slice(18,24)):row[18+solo]));
  return [4,8,12,20,32,40,60,80,100,120,160,200,240,320,400,500,600,800,1000,1200,1600].find(n=>n>=peak*1.025)||Math.ceil(peak/400)*400;
}

// The six complete traces are cached. Only the time cursor moves during playback.
function graphLayer(clip,solo,limit,w,h){
  const g=document.createElement("canvas");
  g.width=$("chart").width;g.height=$("chart").height;
  const ctx=g.getContext("2d"),box=layout($("chart"),false);
  ctx.scale(g.width/w,g.height/h);
  const {top,bottom,x,y}=box,tmax=clip.timeSpan||clip.rows.at(-1)[0];
  axes(ctx,box,limit,4,"");ctx.font=font(w>700?13:12);
  ctx.fillStyle="#647897";ctx.textBaseline="middle";ctx.textAlign="center";
  const step=tmax<=2.5?.5:tmax<=5||w>=650&&tmax<=9?1:2;
  for(let s=0;s<=tmax;s+=step){
    const u=x(s/tmax);
    if(x(1)-u<44)break;
    line(ctx,u,top,u,bottom,"#ecf0f8");
    ctx.fillText(s,u,h-8);
  }
  line(ctx,x(1),top,x(1),bottom,"#ecf0f8");
  ctx.fillText(+tmax.toFixed(1)+" 秒",x(1),h-8);
  for(let i=0;i<6;i++){
    if(solo!==null&&i!==solo)continue;
    ctx.strokeStyle=colors[i];ctx.lineWidth=solo===i?2.6:1.85;
    ctx.lineJoin="round";ctx.beginPath();
    for(const r of clip.rows)ctx.lineTo(x(r[0]/tmax),y(r[18+i]/limit));
    ctx.stroke();
  }
  return g;
}
let layer,lastClip,lastSolo,chartLimit;
function currentChart(clip,frame,solo,hover){
  const canvas=$("chart"),{g,w,h}=setup(canvas),box=layout(canvas,false);
  if(!layer||layer.width!==canvas.width||layer.height!==canvas.height||lastClip!==clip||lastSolo!==solo||clip.timeSpan){
    chartLimit=currentScale(clip,solo);
    layer=graphLayer(clip,solo,chartLimit,w,h);lastClip=clip;lastSolo=solo;
  }
  g.drawImage(layer,0,0,w,h);
  const {top,bottom,x,y}=box,tmax=clip.timeSpan||clip.rows.at(-1)[0];
  const u=x(frame[0]/tmax);
  g.fillStyle="#f4f7ff40";g.fillRect(u,top,x(1)-u,bottom-top);
  g.setLineDash([4,3]);line(g,u,top,u,bottom,"#49689dcc",1.4);g.setLineDash([]);
  for(let i=0;i<6;i++)if(solo===null||solo===i)circle(g,u,y(frame[18+i]/chartLimit),4,colors[i],"#fff",1.5);
  const tip=$("tooltip");
  tip.hidden=hover===null;
  if(hover!==null){
    const row=clip.rows[hover],z=x(row[0]/tmax);
    line(g,z,top,z,bottom,"#617da7");
    tip.innerHTML="<b>"+row[0].toFixed(2)+" 秒 · 毫安</b>"+names.map((label,i)=>
      '<div><i style="background:'+colors[i]+'"></i><span>'+label+'</span><b>'+row[18+i].toFixed(1)+'</b></div>').join("");
    tip.style.left=(z>w*.6?z-tip.offsetWidth-10:z+10)+"px";
    tip.style.top=Math.max(-28,h-tip.offsetHeight-22)+"px";
  }
  return chartLimit;
}
