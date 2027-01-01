"""Local Windows launcher. Only menu item 6 opens the USB camera."""
import json
from pathlib import Path
import subprocess
import sys

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT/"Logs/MuJoCo/GloveVision"
LAB = PROJECT/"Sim/MuJoCo/wearable_lab.py"
TOOLS = PROJECT/"Tools"
OPTIONS = {
    "1":["--live","free"], "2":["--live","pinch"], "3":["--live","cap"],
    "4":["--live","cap","--lock"], "5":["--live","pen"], "9":["--download"],
    "A":["--live","relative"], "T":["--live","temporal"], "G":["--live","anchored"],
    "O":["--live","opposition"], "J":["--live","joint"], "G0":["--live","h-45"]
}
MENU = """
WA100   右手套 35   127.0.0.1:5555
请先关闭 Unity Play 和其他接收程序。按 R 重置，关闭仿真窗口回到菜单。

  1   自由控制，含个人动作模板
  O   实验自由控制，先对掌再弯曲可保持对掌，放松后先弯曲可抑制误对掌
  A   辅助捏合，先稳住留缝，看到 Armed 再轻触
  T   实验时序辅助，留缝到 Local gap 再靠近，张开退出，R 重置
  G   实验定点捏合，稳定留缝约 1 厘米一秒后按 H，完全张开后重设
  J   双指协同实验，和 G 同样按 H，增加持续 0.3 秒的双指判断
  K   实验捏合，留缝约 1 厘米，看到 STEADY 后按 H，读数短暂回落最多保留参考 0.4 秒
  L   零点偏移实验，和 K 同样按 H，对掌与弯曲矛盾时先留缝，食指撤回则取消恢复
  M   到包时序实验，看到 STEADY 后留缝按 H，超时或食指明显撤回后需重设
  N   停顿与保持实验，按 M 的方式留缝按 H，仅读取已到包的手套角度
  NL  在 N 上增加标定保护，食指两路都没有足够余量时拒绝 H，稍放松食指后重试
  G0  原定点捏合对照，容易提前合拢，仅用于仿真比较
  D   纯手套验收，21 步约 151 秒，只记角度，不开相机
  2   精细捏合，留缝 1 厘米稳住半秒按 H，轻触稳住半秒按 T
  3   拧瓶盖，握住后弯小指转腕，松开复位
  4   拧瓶盖，锁腕对照
  5   五指传笔，掌心向上，依次交接
  6   USB 同步采集，确认只拍手和桌面
  7   用全新 A 训练，以其后的 B 测试
  8   重新仿真最近一组 C 并保存动画
  9   下载或校验瓶和笔模型，合计约 2.9 MB
  0   退出
"""


def run(path,*args):
    subprocess.run([sys.executable,"-B","-X","utf8",str(path),*args],cwd=PROJECT,check=True)


def latest(group):
    for d in sorted(ROOT.glob("*-"+group),reverse=True):
        meta = d/"session.json"
        if meta.exists() and json.loads(meta.read_text())["complete"]:
            return d
    raise ValueError("缺少完整的 "+group+" 组")


def launch(k):
    if k in OPTIONS:
        run(LAB,*OPTIONS[k])
    elif k=="K":
        run(LAB.with_name("transition_lab.py"),"--live")
    elif k=="L":
        run(LAB.with_name("guarded_lab.py"),"--live")
    elif k=="M":
        run(LAB.with_name("sampled_lab.py"),"--live")
    elif k=="N":
        run(LAB.with_name("phase_lab.py"),"--live")
    elif k=="NL":
        run(LAB.with_name("phase_limit.py"),"--live")
    elif k=="6":
        run(TOOLS/"wa100_usb_capture.py")
    elif k=="D":
        run(TOOLS/"wa100_usb_capture.py","--plan","D")
    elif k=="7":
        a,b=latest("A"),latest("B")
        if a.name>=b.name:
            raise ValueError("请先完成本轮的独立 B 组")
        if (a/"glove-only.json").exists() or (b/"test-score.json").exists():
            raise ValueError("这批数据已有训练或验收结果。请使用新一轮的 A 和 B。")
        print("A",a.name,"  B",b.name)
        print("本次按提示和图像稳定性筛选，成功后会切换当前模型。旧模型保留在各自 A 文件夹。")
        if input("输入 Y 开始  ").strip().upper()=="Y":
            run(TOOLS/"wa100_usb_train.py",a,b)
    elif k=="8":
        run(LAB,"--replay",latest("C"),"--preview")
    else:
        print("请输入 0 至 9、A、O、T、G、G0、J、K、L、M、N、NL 或 D")


if __name__=="__main__":
    if len(sys.argv)>1:
        run(LAB,*sys.argv[1:])
    else:
        while True:
            print(MENU)
            k=input("请选择  ").strip().upper()
            if k=="0":
                break
            try:
                launch(k)
            except (ValueError, OSError, subprocess.CalledProcessError) as exc:
                print("未完成，请检查上方提示。",exc)
