/* Hand kinematics use millimetres and row-major rotations in the original CAD frames. */
const rad = Math.PI/180;
const add = (a,b) => a.map((x,i)=>x+b[i]);
const sub = (a,b) => a.map((x,i)=>x-b[i]);
const dot = (a,b) => a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
const unit = a => {const length = Math.hypot(...a)||1; return a.map(v=>v/length)};
const cross = (a,b) => [a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]];
const transpose = m => [m[0],m[3],m[6],m[1],m[4],m[7],m[2],m[5],m[8]];
const transform = (m,v) => [0,3,6].map(i=>m[i]*v[0]+m[i+1]*v[1]+m[i+2]*v[2]);
const multiply = (a,b) => [0,3,6].flatMap(i=>transform(transpose(b),a.slice(i,i+3)));
const rz = a => [Math.cos(a),-Math.sin(a),0,Math.sin(a),Math.cos(a),0,0,0,1];
const place = (pose,point) => add(pose.p,transform(pose.r,point));
const bytes = str => Uint8Array.from(atob(str),s=>s.charCodeAt(0));
const clamp = (v,lo,hi) => Math.max(lo,Math.min(hi,v));
const hexRGB = s => [1,3,5].map(i=>parseInt(s.slice(i,i+2),16)/255);

function decodeMesh(part) {
  const points = new Int16Array(bytes(part.points).buffer);
  const vertices = [];
  for(let i=0;i<points.length;i+=3) vertices.push([points[i]/100,points[i+1]/100,points[i+2]/100]);
  return {vertices, indices:new Uint16Array(bytes(part.indices).buffer)};
}

function cylinder() {
  const vertices=[[0,0,0],[0,0,1]], indices=[];
  for(let i=0;i<64;i++){
    const a=i*Math.PI/32, p=[Math.cos(a),Math.sin(a)], j=2+i*2, k=2+(i+1)%64*2;
    vertices.push([...p,0],[...p,1]);
    indices.push(j,k,j+1,k,k+1,j+1,1,j+1,k+1,0,k,j);
  }
  return {vertices,indices};
}

// Smooth tessellated surfaces while keeping the distinct edges of the knuckles.
function normals({vertices,indices}){
  const adjacent=vertices.map(()=>[]), faces=[];
  const buffer=new Float32Array(indices.length*6);
  for(let i=0;i<indices.length;i+=3){
    const a=vertices[indices[i]], b=vertices[indices[i+1]], c=vertices[indices[i+2]];
    const n=unit(cross(sub(b,a),sub(c,a)));
    faces.push(n);
    for(let j=i;j<i+3;j++) adjacent[indices[j]].push(n);
  }
  for(let i=0;i<indices.length;i++){
    const idx=indices[i], n=faces[Math.floor(i/3)], sum=[0,0,0];
    for(const f of adjacent[idx]) if(dot(n,f)>.78){
      for(let j=0;j<3;j++) sum[j]+=f[j];
    }
    buffer.set(vertices[idx],6*i);
    buffer.set(unit(sum),6*i+3);
  }
  return buffer;
}

function renderer(canvas, meshes) {
  const gl=canvas.getContext("webgl",{alpha:true,antialias:true,premultipliedAlpha:true});
  if(!gl) return schematic(canvas);
  function shader(type,code) {
    const s=gl.createShader(type);
    gl.shaderSource(s,code); gl.compileShader(s);
    if(!gl.getShaderParameter(s,gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(s));
    return s;
  }
  const program=gl.createProgram();
  gl.attachShader(program,shader(gl.VERTEX_SHADER,
    'attribute vec3 position, normal; uniform mat3 rotation; uniform vec3 translation, scale, size;'+
    'varying vec3 local, N, eye; void main(){local=position*size;eye=rotation*local+translation;'+
    'N=rotation*normal; gl_Position=vec4(eye*scale,1.0);}'));
  gl.attachShader(program,shader(gl.FRAGMENT_SHADER,[
    'precision highp float; varying vec3 local,N,eye; uniform vec3 tint; uniform float kind,focus;',
    'void main(){',
    'vec3 n=normalize(N); if(n.z<0.) n=-n;',
    'vec3 base=vec3(.74,.79,.88); float steel=0.;float accent=0.;',
    'float y=abs(local.y); float r=length(local.xy);',
    'if(kind<.5){',
    ' if(local.z<16. || (local.z>105. && abs(local.y)<10.) || (local.z>47. && abs(local.x)<35. && abs(local.y)<10.)) steel=1.;',
    ' if((local.z>3. && local.z<5.5) || (local.z>14. && local.z<16.)) accent=1.;',
    '} else if(kind<1.5){steel=1.;}',
    'else if(kind<3.5){',
    ' if(r<8.3 || (kind<2.5 && length(vec2(local.x,y-30.))<8.)) steel=1.;',
    ' if(kind>2.5 && y>34.) accent=1.;',
    '}else if(kind<4.5){',
    ' if(r<8.3) steel=1.; if(y>21.) accent=1.;',
    '}else {accent=1.;',
    ' if(kind>5.5){float a=atan(local.y,local.x);',
    ' if(abs(a+1.57)<.10)base=vec3(1.,.96,.82);else base=tint*(.92+.08*cos(a*32.));accent=0.;}}',
    'base=mix(base,vec3(.16,.205,.295),steel);base=mix(base,tint,accent);',
    'base=mix(base,tint,focus*.44);',
    'float hemi=dot(n,normalize(vec3(-.52,.79,.54)));',
    'float key=max(hemi,0.); float fill=max(dot(n,normalize(vec3(.94,.22,.2))),0.);',
    'float rim=pow(1.-abs(n.z),3.);',
    'vec3 reflected=reflect(vec3(0.,0.,-1.),n);',
    'float shine=pow(max(dot(reflected,normalize(vec3(-.5,.83,.48))),0.),22.);',
    'float band=smoothstep(.72,.92,reflected.x)*smoothstep(-.8,.55,reflected.y);',
    'float ao=kind>.5 && kind<4.5 ? .73+.27*smoothstep(5.,13.,y) : 1.;',
    'vec3 color=base*(.47+.57*key+.27*fill+.12*n.y)*ao;',
    'color+=vec3(.87,.93,1.)*(.41*shine+.22*band+.29*rim);',
    'color+=vec3(.09,.14,.22)*max(-n.y,0.)*.35;',
    'gl_FragColor=vec4(color,1.);}'
  ].join('\n')));
  gl.linkProgram(program);
  if(!gl.getProgramParameter(program,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(program));
  gl.useProgram(program);
  const uniforms={};
  for(const name of ["rotation","translation","scale","tint","kind","size","focus"])
    uniforms[name]=gl.getUniformLocation(program,name);
  const buffers=meshes.map(mesh=>{
    const buffer=gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER,buffer);
    gl.bufferData(gl.ARRAY_BUFFER,normals(mesh),gl.STATIC_DRAW);
    return {buffer,count:mesh.indices.length};
  });
  gl.enable(gl.DEPTH_TEST);
  const attrs=["position","normal"].map(s=>gl.getAttribLocation(program,s));
  attrs.forEach(id=>gl.enableVertexAttribArray(id));
  return ({w,h,px,view,center,objects})=>{
    gl.viewport(0,0,canvas.width,canvas.height);
    gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
    gl.uniform3f(uniforms.scale,2*px/w,2*px/h,-.002);
    for(const obj of objects){
      const {buffer,count}=buffers[obj.mesh];
      gl.bindBuffer(gl.ARRAY_BUFFER,buffer);
      attrs.forEach((id,j)=>gl.vertexAttribPointer(id,3,gl.FLOAT,false,24,12*j));
      gl.uniformMatrix3fv(uniforms.rotation,false,transpose(multiply(view,obj.r)));
      gl.uniform3fv(uniforms.translation,transform(view,sub(obj.p,center)));
      gl.uniform3fv(uniforms.tint,hexRGB(obj.tint));
      gl.uniform1f(uniforms.kind,obj.kind);
      gl.uniform1f(uniforms.focus,obj.focus||0);
      gl.uniform3fv(uniforms.size,obj.size||[1,1,1]);
      gl.drawArrays(gl.TRIANGLES,0,count);
    }
  };
}

// Preserve the forward kinematics and the distance readout on machines without WebGL.
function schematic(canvas) {
  const ctx=canvas.getContext("2d");
  document.querySelector("#notice").hidden=false;
  document.querySelector("#notice").textContent="当前设备使用关节示意图";
  return ({w,h,px,objects,project,tips})=>{
    ctx.setTransform(canvas.width/w,0,0,canvas.height/h,0,0);
    ctx.clearRect(0,0,w,h);
    function link(a,b,width,color){
      ctx.strokeStyle=color;ctx.lineWidth=width*px;ctx.lineCap="round";
      ctx.beginPath();ctx.moveTo(...project(a));ctx.lineTo(...project(b));ctx.stroke();
    }
    const palm=objects[0];
    for(const [i,end] of [3,5,7,9,11].entries()){
      const start=i===0?1:end-1;
      link(place(palm,[0,0,20]),objects[start].p,24,"#536b8e");
      for(let j=start;j<=end;j++){
        link(objects[j].p,j===end?tips[i]:objects[j+1].p,16,j===end?objects[j].tint:"#92a4c1");
        link(objects[j].p,objects[j].p,11,"#2c4365");
      }
    }
    for(const o of objects.slice(12)) link(o.p,place(o,[0,0,o.size[2]]),2*o.size[0],o.tint);
  };
}

function createHand(data,colors,refresh) {
  const canvas=document.getElementById("hand"), marks=document.getElementById("markers");
  const stage=document.getElementById("stage"), camera=document.getElementById("camera");
  const draw=renderer(canvas,[...data.parts.map(decodeMesh),cylinder()]);
  let az,el,roll,zoom,drag,show=true,fixture=false;
  function setView(k){
    [az,el,roll] = (fixture?[[80,12,0],[0,-84,0],[90,2,0]]:[[-19,11,14],[0,0,0],[87,3,0]])[k];
    zoom=1;
    for(const btn of camera.children){
      btn.classList.toggle("active",+btn.dataset.view===k);
      btn.setAttribute("aria-pressed",+btn.dataset.view===k);
    }
    refresh();
  }
  function scale(factor){zoom=clamp(zoom*factor,.6,2.65); refresh()}
  setView(0);
  camera.onclick=e=>{if(e.target.dataset.view!==undefined)setView(+e.target.dataset.view)};
  document.getElementById("reset").onclick=()=>setView(0);
  document.getElementById("measure").onclick=e=>{
    show=!show;e.currentTarget.classList.toggle("active",show);
    e.currentTarget.setAttribute("aria-pressed",String(show));refresh();
  };
  document.getElementById("in").onclick=()=>scale(1.14);
  document.getElementById("out").onclick=()=>scale(1/1.14);
  canvas.onwheel=e=>{e.preventDefault();scale(Math.exp(-e.deltaY*.001))};
  canvas.onpointerdown=e=>{canvas.setPointerCapture(e.pointerId);drag=[e.clientX,e.clientY,az,el]};
  canvas.onpointermove=e=>{
    if(!drag)return;
    az=drag[2]-(e.clientX-drag[0])*.52;el=clamp(drag[3]+(e.clientY-drag[1])*.42,-89,89);
    for(const btn of camera.children){btn.classList.remove("active");btn.setAttribute("aria-pressed",false)}
    refresh();
  };
  canvas.onlostpointercapture=()=>{drag=null};
  canvas.ondblclick=()=>setView(0);
  const drives=[-1,0,1,1,2,2,3,3,4,4,5,5];
  const kinds=[0,1,2,4,2,3,2,3,2,3,2,3];
  return function render(row,clip,key,solo){
    const work=key==="cap"||key==="pen";
    if(work!==fixture){fixture=work;stage.classList.toggle("fixture",work);setView(0)}
    const {width:w,height:h}=canvas.getBoundingClientRect();
    const dpr=Math.min(2,devicePixelRatio||1);
    for(const c of [canvas,marks]){
      if(c.width!==Math.round(w*dpr)||c.height!==Math.round(h*dpr)){
        c.width=Math.round(w*dpr);c.height=Math.round(h*dpr);
      }
    }
    const a=az*rad,e=el*rad;
    const right=[Math.cos(a),Math.sin(a),0],front=[Math.sin(a)*Math.cos(e),-Math.cos(a)*Math.cos(e),Math.sin(e)];
    const view=multiply(rz(roll*rad),[...right,...cross(front,right),...front]);
    const px=Math.min(h/(work?316:w<500?270:249),w/(work?368:255))*zoom;
    const center=work?[0,16,135]:[9,-11,99];
    const project=p=>{const q=transform(view,sub(p,center));return [w/2+q[0]*px,h/2-q[1]*px]};
    const root=work?{r:multiply(rz(row[24]*rad),[1,0,0,0,0,-1,0,1,0])}:{r:rz(0),p:[0,0,0]};
    if(work)root.p=sub([0,0,145],transform(root.r,[37,-75,114]));
    const objects=[];
    data.parts.forEach((part,i)=>{
      const parent=objects[part.parent]||root, delta=part.axis*row[1+part.joint]*rad;
      const r=multiply(multiply(parent.r,part.rotation),rz(delta));
      objects.push({mesh:i,kind:kinds[i],tint:colors[drives[i]]||"#3a6bfa",focus:solo!==null&&drives[i]===solo?1:0,
                    r,p:place(parent,part.xyz)});
    });
    const tips=data.pads.map(([id,offset])=>place(objects[id],offset));
    if(work){
      const solid=(radius,low,high,tint,spin=false)=>objects.push({mesh:12,r:rz(spin?row[25]*rad:0),
        p:[0,0,low],size:[radius,radius,high-low],kind:spin?6:5,tint});
      solid(51,-1,4,"#9db2d6");solid(47,4,5,"#d6e3f7");
      if(key==="cap"){
        solid(27,5,104,"#467acf");solid(27.2,22,25,"#accfff");solid(27.2,85,88,"#accfff");
        solid(11,104,134,"#204288");
        solid(clip.radius,137.5+row[26],152.5+row[26],"#fa823d",true);
      }else{
        solid(10,4,50,"#324566");solid(3,50,53,"#96b0ce");
        solid(clip.radius,53,157,"#ff633d",true);
        solid(clip.radius+.05,53,63,"#202d44");solid(clip.radius+.05,147,157,"#202d44");
      }
    }
    draw({w,h,px,view,center,objects,project,tips});
    const ctx=marks.getContext("2d");
    ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,w,h);
    const [t,f]=tips.map(project);
    if(show&&!work){
      ctx.strokeStyle="#5277b4aa";ctx.setLineDash([4,4]);ctx.lineWidth=1.35;
      ctx.beginPath();ctx.moveTo(...t);ctx.lineTo(...f);ctx.stroke();ctx.setLineDash([]);
      for(const [i,pos] of [[1,t],[2,f]]){
        ctx.fillStyle=colors[i];ctx.strokeStyle="#fff";ctx.lineWidth=1.6;
        ctx.beginPath();ctx.arc(...pos,3.6,0,2*Math.PI);ctx.fill();ctx.stroke();
      }
    }
    if(show && !clip.preview && key!=="edit" && w>=465 && zoom<=1.2){
      // Label the drive, not the force at the fingertip. Thumb opposition is at the base.
      const anchor=i=>project(i===0?objects[1].p:objects[[1,2,4,6,8,10][i]].p);
      let left=clip.drive>1?clip.drive:2, right=clip.drive===0?0:1;
      if(key==="axes"){
        const phase=clip.phases.findLast(p=>p[0]<=Math.round(row[0]*100)-1&&p[1]!=="伸展")?.[1];
        const moving=names.findIndex(name=>phase?.startsWith(name));
        if(moving>=2)left=moving;
        if(moving===0)right=0;
      }
      for(const i of solo===null?[left,right]:[solo]){
        const [u,v]=anchor(i), side=solo===null?i===right:u>w/2;
        const bw=w<580?87:w>740?112:99, bh=w<580?46:52;
        const x=side?w-bw-w*.041:w*.041, y=clamp(v-bh*.65,h*.24,h*.52-bh);
        const edge=side?x:x+bw;
        if((side?edge-u:u-edge)<13 || v<8 || v>h-8)continue;
        ctx.save();
        ctx.strokeStyle=colors[i]+"90";ctx.lineWidth=1.15;
        ctx.beginPath();ctx.moveTo(edge,y+bh*.5);ctx.lineTo((edge+u)*.5,y+bh*.5);
        ctx.lineTo(u,v);ctx.stroke();
        circle(ctx,u,v,7,colors[i]+"42");circle(ctx,u,v,3.6,colors[i],"#fff",1.45);
        ctx.beginPath();ctx.roundRect(x,y,bw,bh,9);ctx.fillStyle="#ffffffea";
        ctx.shadowColor="#223d7212";ctx.shadowOffsetY=2;ctx.shadowBlur=7;ctx.fill();
        ctx.shadowBlur=0;ctx.shadowOffsetY=0;ctx.strokeStyle="#dbe4f5";ctx.lineWidth=1;ctx.stroke();
        circle(ctx,x+13,y+14,3.5,colors[i]);
        ctx.textBaseline="middle";ctx.font=font(w>740?13:12);ctx.fillStyle="#455977";
        ctx.fillText(names[i],x+22,y+14);
        ctx.font=font(bh===46?16:18,600);ctx.fillStyle="#192e52";
        const amp=row[18+i].toFixed(1);
        ctx.fillText(amp,x+10,y+bh-15);
        const end=x+14+ctx.measureText(amp).width;
        ctx.fillStyle="#5c7396";ctx.font=font(11);
        ctx.fillText("毫安",end,y+bh-14);
        ctx.restore();
      }
    }
    return Math.hypot(...sub(tips[0],tips[1]));
  };
}
