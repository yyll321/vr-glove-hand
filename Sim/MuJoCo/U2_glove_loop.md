# U2 手套 → MuJoCo → Unity

在图形编辑器 Play 实测了六路输入、11 轴回读、断连保持和快速握拳保护。**旧链路 <2° 的总验收失败**。固定 1:1 耦合无法同时复现独立映射的近节和远节。`full` 还受到防穿模保护限制。

## 映射和时钟

U2 使用当前场景的 `Wa100UdexRealArticulationMapper` 和 `Network.TryGetAngleSnapshot`。旧驱动和 U2 共用 `MappedTarget()`，因此角色固定、符号、死区、比例和限位来自同一套映射。接收时刻和该角色的参数一起发布，以便配对反馈时延。

出站顺序从 `wa100.xml` 的 actuator 读取，精确为 `Thumb_J1`、`Thumb_J2`、`Index_Finger_J1`、`Middle_Finger_J1`、`Ring_Finger_J1`、`Little_Finger_J1`。`Thumb_J1_Yaw` 的负角取反后为 MuJoCo 正向闭合角。`Thumb_J3` 由 equality 跟随 `Thumb_J2`，回读到 Unity 时取负。其余四个远节由各自 equality 跟随。`Thumb_J1_Pitch` 延续 U1 的 `unmapped` 规则。

MuJoCo 是 1 ms 主时钟，按六轴限位 `[0, 1.57] rad` 钳制命令，闭合和张开目标分别限速 100°/s 和 160°/s。这两个速率取自正式场景的保持组件。每 20 步返回 11 个实际关节位置。手套完整新帧超时 200 ms 后锁存实际位置并清零速度，时钟继续推进。Unity 在回包中断时保持上一帧，检测到 MuJoCo 重启时等待手动重新启用。

## Play 验收数据

软件手势通过独立的 `127.0.0.1:15557` 送入原 HandDriver 接收脚本，共 6 个手势各 3 次。水池 WA100 保留原 articulation 驱动作为对照，海底 WA100 使用 U2 显示。同一 UDP 手套帧供两套模型读取。全表的旧/新误差按 Unity 角度约定逐轴比较。

| 手势 | 旧链路对 U2 的 11 轴最大差 | <2° |
| --- | ---: | --- |
| 张手 | 0.022° | pass |
| 半握 | 0.671° | pass |
| 全握 | 25.283° | fail，防穿模保护停住 |
| 捏 | 0.660° | pass |
| 指示 | 0.590° | pass |
| 点赞 | 0.571° | pass |
| 历史实采样本回放 | 11.843° | fail，旧远节独立映射 |

- 六个手势的 MuJoCo 对 Unity 实际 Transform 回读最大差 <0.000020°。三次同样帧回放的六轴最大跨距 <0.001°。真实佩戴的重复性留待采集。
- 取得 1,510 个可配对时延样本。从 HandDriver UDP 接收到 Unity 写入关节 Transform，p50 **20.103 ms**，p99 **89.726 ms**。硬件采样前端的时延需要带真实采样时间戳的数据。
- 停掉一次快速闭合中的手套输入，超时锁存后 11 轴漂移为 **0°**。服务实测 42,575 次活动物理步，0 warning。
- 1 ms 步进中对 54 对几何做有符号距离检查，覆盖不同手指、指尖对掌座及非相邻拇指段。CAD 装配处的贴合件保留原几何。快速 `full` 在拇指尖与食指远节接近时保持，检查的已接受轨迹最大穿透为 **0 mm**，稳定窗内转角波动为 **0°**。A1b `full` 静态关键帧的这两个凸包原有约 2.59 mm 重叠，U2 防穿模会在目标前停住。[MuJoCo 有符号距离](https://mujoco.readthedocs.io/en/3.3.7/APIreference/APIfunctions.html#mj-geomdistance)
- 旧实采回放的无名指近节为 **30°**、远节为 **42.4°**。任一严格 1:1 的新姿态相对这两个目标的最大绝对误差下界为 **6.2°**。实际 U2 远节约 **30.56°**，旧远节与它的差为 **11.84°**。[旧回放验收源码](../../Assets/Underwater/Editor/UnderwaterGloveSandChecks.cs)

## 运行与复验

在项目根目录启动同一台电脑上的 MuJoCo 服务。复用 U1 安装的 Python 运行目录。

```powershell
$env:PYTHONPATH = (Resolve-Path -LiteralPath 'Logs/MuJoCo/u1-runtime').Path
& 'D:/软件/Miniconda3/python.exe' -B Sim/MuJoCo/u2_bridge.py
```

Unity 打开 A1b 的 `UnderwaterRadarSurveyEditable`，进入 Play，在 **Tools → Underwater → U2 Glove MuJoCo Display** 选择手并启用闭环。真实手套沿用现有 HandDriver 发送设置。点击 **打印 11 轴对照** 可查看当前回读。退出 U2 时交还场景原控制，暂停输入选项保持 U2 显示并让服务进入超时保持。

隔离回放在 Edit 模式通过 **Tools → Underwater → U2 Verify Glove Replay in Play** 启动。`--verify-safety` 可独立验证限位、速率、防穿模和停止。结果集中到 `Logs/MuJoCo/U2`，其中 `unity_report.json` 含逐轴原生对照，`service_report.json` 含服务实测，`safety_report.json` 含安全回归。
