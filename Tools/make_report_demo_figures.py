"""Arrange actual Unity captures; do not synthesize or retouch scene content."""
from pathlib import Path
import json
import shutil
from PIL import Image,ImageDraw,ImageFont

root=Path(__file__).resolve().parents[1]
source=root/'Logs/PresenceResearch/R06'
output=root/'Documentation/figures/report-20261112'
output.mkdir(parents=True,exist_ok=True)
report=json.loads((source/'review.json').read_text(encoding='utf-8-sig'))
if not report['passed']:
    raise SystemExit('Review failed; refusing to package captures as a verified demo')
fontpath='C:/Windows/Fonts/msyh.ttc'
font=lambda size: ImageFont.truetype(fontpath,size)
def pair(filename,title,left,right,leftlabel,rightlabel,caption):
    canvas=Image.new('RGB',(1800,760),'#f6f7f7');draw=ImageDraw.Draw(canvas)
    draw.text((35,18),title,font=font(34),fill='#142d36')
    for x,name,label in [(35,left,leftlabel),(925,right,rightlabel)]:
        draw.text((x,74),label,font=font(26),fill='#205b65')
        shot=Image.open(source/(name+'.png')).convert('RGB');shot.thumbnail((840,525),Image.Resampling.LANCZOS)
        canvas.paste(shot,(x,120))
    draw.text((35,671),caption,font=font(24),fill='#243c44')
    draw.text((35,713),'实际 Unity 运行截图｜外部观察相机｜标准轨迹回放，非真人实验结果',font=font(21),fill='#5d6a6f')
    canvas.save(output/filename,quality=94)
pair('contact-comparison.jpg','沙面接触后的局部环境响应','02-original-trace','05-enhanced-trace',
     '原版：已有几何沙痕','增强版：沙痕＋局部扬沙＋作业照明','增强效果由新挖动的沙量触发，停手后泥沙随流漂移并消散。')
pair('lighting-comparison.jpg','作业区照明','01-original-workbench','03-enhanced-workbench',
     '原版','增强版：工具附近的作业灯','照明跟随作业工具；按右手 A 可关闭。')
pair('sediment-recovery.jpg','接触后的变化过程','04-enhanced-during-trace','08-recovery',
     '划沙过程中：局部扰动','停止后：云团变淡，沙痕仍然可见','物理沙面与短时悬浮泥沙分开更新，避免整个视野持续变浑浊。')
for name in ['09-system','04-enhanced-during-trace','08-recovery','07-impact']:
    shutil.copy2(source/(name+'.png'),output/(name+'.png'))
def clip(names,filename):
    frames=[]
    for path in names:
        scene=Image.open(path).convert('RGB');scene.thumbnail((960,600),Image.Resampling.LANCZOS)
        canvas=Image.new('RGB',(960,650),'#f6f7f7');canvas.paste(scene,(0,50))
        ImageDraw.Draw(canvas).text((16,10),'Unity 实际渲染｜标准脚本演示｜离线抓帧',font=font(23),fill='#243c44')
        frames.append(canvas)
    if frames:
        durations=[]
        for i,path in enumerate(names):
            elapsed=names[i+1].stat().st_mtime-path.stat().st_mtime if i+1<len(names) else 1.5
            durations.append(int(max(.06,min(1.5,elapsed))*1000))
        frames[0].save(output/filename,save_all=True,append_images=frames[1:],duration=durations,loop=0,optimize=False)
clip(sorted(source.glob('trace-*.png'))+[source/'06-trace-drift.png',source/'08-recovery.png'],'sand-contact.gif')
clip(sorted(source.glob('drop-*.png')),'free-drop.gif')
(output/'provenance.json').write_text(json.dumps({'source':str(source),'capture':report,'notes':'Compositions preserve scene pixels except uniform scaling. GIF is offline captured frames, not a measurement of HMD frame rate.'},ensure_ascii=False,indent=2),encoding='utf-8')
print(output)
