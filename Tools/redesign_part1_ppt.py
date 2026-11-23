"""Redesign the user's saved two-slide deck while retaining its theme and image.
Only a new PPTX is written. PowerPoint renders/validates the resulting native objects.
"""
from pathlib import Path
from copy import deepcopy
import hashlib
import json
import zipfile
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
FOLDER=ROOT/'Documentation/part1-redesign-source'
SOURCE=FOLDER/'user-edited-original.pptx'
OUTPUT=ROOT/'Documentation/Part1阶段汇报_连续反馈与同源闭环_重设计版.pptx'
P='http://schemas.openxmlformats.org/presentationml/2006/main'
A='http://schemas.openxmlformats.org/drawingml/2006/main'
R='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
NS={'p':P,'a':A,'r':R}
for prefix,uri in NS.items(): ET.register_namespace(prefix,uri)
def e(parent,ns,tag,attrs=None):return ET.SubElement(parent,'{'+ns+'}'+tag,attrs or {})
def emu(value):return str(round(value*9525))
BLUE='193E69';INK='263B4F';MUTED='607D98';LIGHT='EDF3F8';RED='AD3B3B';WHITE='FFFFFF';RULE='CCD9E5'
counter=100
tree=None

def xfrm(parent,x,y,w,h,**attrs):
    xf=e(parent,A,'xfrm',attrs);e(xf,A,'off',{'x':emu(x),'y':emu(y)});e(xf,A,'ext',{'cx':emu(w),'cy':emu(h)})
    return xf
def fill(parent,color):
    if color:e(e(parent,A,'solidFill'),A,'srgbClr',{'val':color})
    else:e(parent,A,'noFill')
def nv(parent,name,kind='sp'):
    global counter
    counter+=1
    n=e(parent,P,'nvSpPr' if kind=='sp' else 'nvCxnSpPr')
    e(n,P,'cNvPr',{'id':str(counter),'name':name})
    e(n,P,'cNvSpPr' if kind=='sp' else 'cNvCxnSpPr');e(n,P,'nvPr')
def shape(name,x,y,w,h,color=None,stroke=None,preset='rect',rotation=None):
    s=e(tree,P,'sp');nv(s,name);sp=e(s,P,'spPr');xfrm(sp,x,y,w,h,**({'rot':str(round(rotation*60000))} if rotation else {}))
    e(e(sp,A,'prstGeom',{'prst':preset}),A,'avLst');fill(sp,color)
    ln=e(sp,A,'ln',{'w':'17145'});fill(ln,stroke)
    return s
def text(name,value,x,y,w,h,size=22,bold=False,color=INK,align='l'):
    s=shape(name,x,y,w,h);tb=e(s,P,'txBody');e(tb,A,'bodyPr',{'wrap':'square','lIns':'0','rIns':'0','tIns':'0','bIns':'0','anchor':'t'});e(tb,A,'lstStyle')
    for line in value.split('\n'):
        p=e(tb,A,'p');pp=e(p,A,'pPr',{'algn':align});e(e(pp,A,'lnSpc'),A,'spcPct',{'val':'100000'});e(e(pp,A,'spcAft'),A,'spcPts',{'val':'0'})
        r=e(p,A,'r');pr=e(r,A,'rPr',{'lang':'zh-CN','sz':str(round(size*75)),'b':'1' if bold else '0','dirty':'0'});fill(pr,color)
        for tag in ('latin','ea','cs'):e(pr,A,tag,{'typeface':'Microsoft YaHei'})
        e(r,A,'t').text=line
        e(p,A,'endParaRPr',{'lang':'zh-CN','sz':str(round(size*75))})
    return s
def line(name,x1,y1,x2,y2,color=BLUE,arrow=False,width=1.5):
    s=e(tree,P,'cxnSp');nv(s,name,'line');sp=e(s,P,'spPr')
    attrs={}
    if x2<x1:attrs['flipH']='1'
    if y2<y1:attrs['flipV']='1'
    xfrm(sp,min(x1,x2),min(y1,y2),abs(x2-x1),abs(y2-y1),**attrs)
    e(e(sp,A,'prstGeom',{'prst':'line'}),A,'avLst');ln=e(sp,A,'ln',{'w':str(round(width*12700))});fill(ln,color)
    if arrow:e(ln,A,'tailEnd',{'type':'triangle','w':'sm','len':'sm'})
    return s
def reset_slide(root,keep_picture=False):
    global tree
    tree=root.find('p:cSld/p:spTree',NS)
    pictures=tree.findall('p:pic',NS)
    picture=deepcopy(pictures[0]) if keep_picture and pictures else None
    for child in list(tree):
        if child.tag not in ('{'+P+'}nvGrpSpPr','{'+P+'}grpSpPr'):tree.remove(child)
    bg=root.find('p:cSld/p:bg',NS)
    if bg is not None:root.find('p:cSld',NS).remove(bg)
    shape('White canvas',0,0,1280,720,WHITE)
    return picture
def title(main,sub,index):
    text('Slide title',main,40,25,1200,58,40,True,BLUE)
    text('Slide subtitle',sub,40,92,1200,34,22,False,MUTED)
    line('Title rule',40,134,1240,134,RULE,width=.8)
    text('Page number',str(index).zfill(2),1208,691,32,22,15,False,BLUE,'r')
def put_picture(pic,x,y,w,h):
    if pic is None:raise RuntimeError('User deck has no original project image')
    xf=pic.find('p:spPr/a:xfrm',NS)
    xf.find('a:off',NS).attrib.update(x=emu(x),y=emu(y))
    xf.find('a:ext',NS).attrib.update(cx=emu(w),cy=emu(h))
    tree.append(pic)
def table(name,x,y,widths,rows,row_height=36):
    global counter
    counter+=1;gf=e(tree,P,'graphicFrame');n=e(gf,P,'nvGraphicFramePr');e(n,P,'cNvPr',{'id':str(counter),'name':name});e(n,P,'cNvGraphicFramePr');e(n,P,'nvPr')
    xf=e(gf,P,'xfrm');e(xf,A,'off',{'x':emu(x),'y':emu(y)});e(xf,A,'ext',{'cx':emu(sum(widths)),'cy':emu(row_height*len(rows))})
    data=e(e(gf,A,'graphic'),A,'graphicData',{'uri':'http://schemas.openxmlformats.org/drawingml/2006/table'});tbl=e(data,A,'tbl');e(tbl,A,'tblPr',{'firstRow':'1','bandRow':'0'});grid=e(tbl,A,'tblGrid')
    for w in widths:e(grid,A,'gridCol',{'w':emu(w)})
    for ri,row in enumerate(rows):
        tr=e(tbl,A,'tr',{'h':emu(row_height)})
        for value in row:
            tc=e(tr,A,'tc');tb=e(tc,A,'txBody');e(tb,A,'bodyPr');e(tb,A,'lstStyle');p=e(tb,A,'p');e(p,A,'pPr',{'algn':'ctr'})
            run=e(p,A,'r');pr=e(run,A,'rPr',{'lang':'zh-CN','sz':str(round((21 if ri==0 else 20)*75)),'b':'1' if ri==0 else '0'});fill(pr,WHITE if ri==0 else BLUE)
            for tag in ('latin','ea','cs'):e(pr,A,tag,{'typeface':'Microsoft YaHei'})
            e(run,A,'t').text=value
            prop=e(tc,A,'tcPr',{'marL':emu(8),'marR':emu(8),'marT':emu(6),'marB':emu(4),'anchor':'ctr'})
            for edge in ('lnL','lnR','lnT','lnB'):fill(e(prop,A,edge,{'w':'6350'}),RULE)
            fill(prop,BLUE if ri==0 else WHITE)
def notes(root,value):
    for s in root.findall('.//p:sp',NS):
        ph=s.find('p:nvSpPr/p:nvPr/p:ph',NS)
        if ph is not None and ph.get('type')=='body':
            tb=s.find('p:txBody',NS)
            for child in list(tb):
                if child.tag=='{'+A+'}p':tb.remove(child)
            for para in value.split('\n'):
                p=e(tb,A,'p');r=e(p,A,'r');e(r,A,'t').text=para
            return
    raise RuntimeError('No editable notes body in source deck')

z=zipfile.ZipFile(SOURCE);files={n:z.read(n) for n in z.namelist()};source_hash=hashlib.sha256(SOURCE.read_bytes()).hexdigest()
s1=ET.fromstring(files['ppt/slides/slide1.xml']);pic=reset_slide(s1,True)
title('第一层：让触觉连续回应动作阻力','设计动作—感知闭环：从一次碰撞提示，转为随动作推进的连续反馈',1)
put_picture(pic,40,163,530,331.25)
# Recreate the user's editable silt highlight at the same image-relative location.
shape('User silt highlight',40+530*.36-22,163+331.25*.493-20,44,40,None,RED,'ellipse')
text('Project figure caption','Unity 沙面回放：接触点局部扬沙与沙痕',40,507,530,32,21,True,BLUE)
text('Project figure provenance','标准探针回放，用于观察接触位置与反馈响应。',40,544,530,28,18,False,MUTED)

text('Mapping heading','连续阻力如何转成反馈',620,163,620,35,27,True,BLUE)
text('Physical observation','输入：压入深度 d、接触面积 A、末端速度 v',620,214,620,32,22)
text('Shared drive label','计算虚拟阻力 R、变化率 dR/dt 与耗散功率 P',620,258,620,32,22)
shape('Drive equation background',620,305,620,60,LIGHT)
text('Actual Part1 bounded drive','q = 1 − exp(−P/P₀ − |dR/dt|/G₀)',638,320,584,35,25,True,BLUE)
text('Vibration mapping','脉冲密度为 12q Hz；幅度随深度与面积变化。',620,385,620,32,22)
text('Haptic status','已实现为可选 PICO 振动；主条件默认关闭。',620,425,620,30,19,False,MUTED)
text('Implementation status heading','已完成的动作回应',620,477,620,34,26,True,BLUE)
text('Implementation status','沙面接触 → 连续阻力采样 → 声音与扬沙联动',620,520,620,32,22)
text('Proxy status','阻力为虚拟估计；物体重量的触觉还原待扩展。',620,557,620,28,18,False,MUTED)

line('Evidence divider',40,600,1240,600,RULE,width=.8)
text('Brown result','Brown 等：新手认知负荷降低 24.3%，定位精度提高 28.3%。[1]',40,615,1200,31,23,True,BLUE)
text('Brown experimental scope','专用软触觉板与横流导航实验；SubSense 提供夹爪位置和抓取状态反馈。[2]',40,653,1200,29,19,False,MUTED)
text('First slide sources','[1] Brown 等，JFR，2025  ·  [2] Chen 等，OCEANS，2025  ·  详细文献与讲稿见备注',40,694,1140,21,15,False,MUTED)

s2=ET.fromstring(files['ppt/slides/slide2.xml']);reset_slide(s2)
title('第二层：让多通道反馈共享同一个物理来源','接触反馈共用物理状态、采样编号与源时间；操作者再据此调整动作',2)
shape('Action observation',40,206,220,97,LIGHT)
text('Action input heading','动作与环境接触',57,220,190,33,25,True,BLUE)
text('Action input variables','深度 · 面积 · 速度',57,266,190,28,18,False,MUTED)
line('Input to shared frame',268,254,317,254,BLUE,True,1.8)
shape('Single shared physical state',330,184,340,137,BLUE)
text('State packet heading','统一物理状态包',348,199,304,33,26,True,WHITE)
text('State packet variables','R、dR/dt、P → q',348,247,304,30,22,False,WHITE)
text('State packet timestamps','同一 sequence、producedAt、接触位置',348,290,304,25,16,False,WHITE)
line('Shared frame trunk in',678,254,714,254,BLUE,width=1.8)
line('Shared frame branching',714,183,714,334,BLUE,width=1.8)
output_rows=[(158,'视觉','局部扬沙强度随 q 连续变化'),(234,'声音','低频与颗粒摩擦层强度随 q 变化'),(310,'振动（可选）','脉冲密度随 q；幅度随深度与面积')]
for i,(y,label,body) in enumerate(output_rows):
    line('Shared channel '+str(i),714,y+24,750,y+24,BLUE,True,1.7)
    shape('Channel rule '+str(i),765,y,4,49,BLUE)
    text('Channel label '+str(i),label,784,y,198,27,22,True,BLUE)
    text('Channel mapping '+str(i),body,784,y+30,450,26,19,False,INK)
# Return path explicitly links the sensory consequences to the next action.
line('Feedback return right',1250,183,1250,384,MUTED,width=1.0)
line('Feedback return down',1190,183,1250,183,MUTED,width=1.0)
line('Feedback return bottom',1250,384,151,384,MUTED,width=1.0)
line('Feedback back to action',151,384,151,311,MUTED,True,1.0)
shape('Return label background',344,368,704,31,WHITE)
text('Sensory adjustment','感知后果 → 调整下压速度或闭合程度 → 更新同一状态',356,370,680,29,21,True,BLUE)

text('Completed implementation heading','本项目已完成',40,432,650,34,27,True,BLUE)
text('Completed visual audio loop','动作、连续接触声与局部扬沙已联动。',40,477,650,31,22)
text('Software validation status','49 项工程检查通过；头显已确认声音可听。',40,518,650,31,22)
text('Validation boundary','采样与调度可追溯；实际外设同步和效果待验证。',40,559,650,29,19,False,MUTED)
table('A0 A1 A2 controlled comparison',738,430,[155,195,150],[['条件','额外声音延迟','声音增益'],['A0 同步','0 ms','100%'],['A1 延迟','150 ms','100%'],['A2 强度','0 ms','60%']],38)
text('Repeatable task','固定任务：轻压 → 加速 → 停住 → 抽出',40,606,650,29,21,True,BLUE)
text('Human evaluation','评价：失配觉察、控制感与自然程度',738,606,502,29,21,True,BLUE)
line('Literature divider',40,648,1240,648,RULE,width=.8)
text('MR UBi literature grounding','文献参照：MR-UBi 将反应扭矩同时用于视觉编码和双边力觉反馈。[3]',40,660,1200,29,21,False,MUTED)
text('Second slide sources','[3] Nishi 等，IEEE Access，2026  ·  实现进展截至 2026-11-12 15:23；详见备注',40,696,1140,20,15,False,MUTED)

notes1='''讲解建议（约 45 秒）：这一层关注反馈是否连续跟随动作。手指入沙时，系统根据接触深度、面积和速度观察虚拟阻力、阻力变化率和功率，再计算有界共享驱动 q。连续接触声与扬沙已经接入。PICO 振动通道的脉冲密度为 12q Hz，幅度由深度与面积共同决定，可选且主条件默认关闭。这里的 Hz 指脉冲包络密度，不是振动载波频率。目标是让入沙、推进、保持和抽离产生可追踪的连续后果，而不只在接触瞬间提示一次。
与用户修改稿保持一致：保留蓝白风格、原项目图片及扬沙圈注，突出“动作同时有声音和扬沙”；继续排除 WA100 装配/关节修正，不恢复用户删去的运动参照章节。
已完成/待验证：本页依据 Part 1/R07 和截至 2026-11-12 15:23 的声音修复成果。阻力是几何及简化模型的虚拟估计，未使用真实测力设备；物体重量的触觉还原尚未完成。PICO 振动不等于持续机械阻力。
文献核对 [1]：Joshua Brown, Ildar Farkhatdinov, Michael Jenkin. ROV Teleoperation in the Presence of Cross-Currents Using Soft Haptics. Journal of Field Robotics, 42(6), 2580–2593, 2025. DOI: 10.1002/rob.22533. https://onlinelibrary.wiley.com/doi/full/10.1002/rob.22533 。原文摘要报告新手认知负荷降低 24.3%、定位精度提高 28.3%。这些是软触觉板、粒子阻塞及音圈振动在受控横流导航实验中的结果，是本项目的设计依据，未作为本项目实验结果。
文献核对 [2]：Ruo Chen, David Blow, Adnan Abdullah, Md Jahidul Islam. SubSense: VR-Haptic and Motor Feedback for Immersive Control in Subsea Telerobotics. OCEANS 2025 Great Lakes; arXiv:2510.02594. https://arxiv.org/html/2510.02594v1 。该文采用电位器反馈夹爪位置、按钮检测抓取状态；腕部振动在按钮按下时启动，持续 2 秒或释放即停。因此引用的是动作/抓取状态反馈思路，不把它写成已经实现阻力梯度连续映射的直接证据。
图像来源：沿用用户原稿中实际 Unity 标准探针回放截图，保留原始图像字节，重新排布可编辑红圈扬沙标注。图片不是人体实验或真机抓取验证。'''
notes2='''讲解建议（约 45 秒）：这一层关注多通道是否有共同的因果来源。本项目把虚拟阻力、变化率、功率及共享驱动放进一个状态包，保留同一采样编号、源时间与接触位置。局部扬沙、连续低频/颗粒摩擦声以及可选振动都读取这份状态。操作者观察后果后调整动作，下一次接触又更新同一状态，构成动作—感知闭环。
实现细节：Part 1 的 q=1−exp(−P/P_ref−|dR/dt|/G_ref)，P_ref=0.25 W、G_ref=20 N/s 为工程参数。视觉发射率与 q 相关，声音幅度与 q 和声音增益相关，振动密度为 12q Hz，振幅另由同一包内的深度与面积导出。不能把“各通道都仅正比于阻力梯度”写成现有算法。背景水声属于独立环境声音。
验证：49 项工程检查覆盖共享采样、时序/增益、状态清理和数据导出。Windows/PICO 声音通路修复后，用户确认测试声和接触声可听。软件时间戳一致不证明外设实际起效时间已同步，也不构成人体临场感显著提升的证据。
对照：A0 不额外加入声音延迟、声音增益 100%；A1 增加 150 ms 声音延迟；A2 声音增益 60%。相同任务下记录失配觉察、控制感和自然程度。旧 A0/A2 因无声而未测的记录保持未测。R09 新增机械声/静态负载声及 16:25 的新观察不纳入本次截止时间。
文献 [3]：Kohei Nishi, Masato Kobayashi, Yuki Uranishi. MR-UBi: Mixed Reality-Based Underwater Robot Arm Teleoperation System With Reaction Torque Indicator via Bilateral Control. IEEE Access, 14, 40137–40146, 2026. DOI: 10.1109/ACCESS.2026.3672494. https://mertcookimg.github.io/mr-ubi/ ；公开稿 https://arxiv.org/html/2510.20407v1 。原系统以反应扭矩观察器及双边控制反馈力觉，并在 MR 视野中用条长和颜色补充同一扭矩信息。16 人研究报告扭矩控制、可用性和工作负荷改善。这里借鉴同源编码，未把其双边力反馈执行器或结果等同于本项目 PICO 设备。'''

files['ppt/slides/slide1.xml']=ET.tostring(s1,encoding='utf-8',xml_declaration=True)
files['ppt/slides/slide2.xml']=ET.tostring(s2,encoding='utf-8',xml_declaration=True)
for i,value in enumerate((notes1,notes2),1):
    name=f'ppt/notesSlides/notesSlide{i}.xml';root=ET.fromstring(files[name]);notes(root,value);files[name]=ET.tostring(root,encoding='utf-8',xml_declaration=True)
if OUTPUT.exists():
    previous=hashlib.sha256(OUTPUT.read_bytes()).hexdigest()
    # This path is exclusively our generated revised deliverable, not the user source.
else:previous=None
with zipfile.ZipFile(OUTPUT,'w',zipfile.ZIP_DEFLATED) as dest:
    for name,data in files.items():dest.writestr(name,data)
assert hashlib.sha256(SOURCE.read_bytes()).hexdigest()==source_hash
provenance=dict(source=str(SOURCE.relative_to(ROOT)),sourceSha256=source_hash,output=str(OUTPUT.relative_to(ROOT)),outputSha256=hashlib.sha256(OUTPUT.read_bytes()).hexdigest(),slides=2,
    preserved=['original slide dimensions','masters and theme','Microsoft YaHei font','original project image','user silt highlight intent','no motion-reference section','no WA100 correction work'],
    factCorrections=['SubSense uses position feedback and binary grasp vibration; not a resistance-gradient continuous feedback demonstration','Brown percentages are from the cited soft-touchpad study, not this project','Part1 uses bounded power+gradient drive, not a strict frequency proportionality law','PICO vibration is optional and off in the main condition'],
    literature=[{'id':1,'doi':'10.1002/rob.22533','url':'https://onlinelibrary.wiley.com/doi/full/10.1002/rob.22533'},{'id':2,'arxiv':'2510.02594','url':'https://arxiv.org/html/2510.02594v1'},{'id':3,'doi':'10.1109/ACCESS.2026.3672494','url':'https://mertcookimg.github.io/mr-ubi/'}])
(FOLDER/'redesign-provenance.json').write_text(json.dumps(provenance,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(dict(output=str(OUTPUT),slides=2,sha256=provenance['outputSha256']),ensure_ascii=False))
