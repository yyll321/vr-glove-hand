# U3b 三指抓取

## 两指基线转出诊断

以原 U3 `trace.jsonl` 中开始闭合的 8.020 s 为姿态基准。将两个四元数归一化后，取 `2 acos(|q·q_start|)`。首次失去接触是抬升期间拇指或中指法向力首次低于 0.10 N 的回读帧。

在 14.140–14.640 s 窗口内，失联前的最大转角为 **13.229°**（14.620 s）。14.640 s 时两指接触力同时归零，转角已达 **17.076°**。用抬升起点作姿态基准，失联前的最大转角仍为 13.195°。超过 5° 判据，原案例判为转出。诊断图和数据在 `Logs/MuJoCo/U3b/u3_rotation_before_loss.png` 和 `u3_rotation_diagnosis.json`。

## 三指布置

- 拇指和中指从两侧对夹，食指从相邻侧面接触。重新放置指尖代理垫和腕部下降位置，使受力靠近质心。手套沿用原 HandDriver 和原六轴映射，腕部导轨单独控制。
- 旧垫是半径 6 mm 的球。现在使用半径 4.5 mm、厚 2 mm 的平顶圆柱，按受载姿态对齐圆面。求解器开启 `multiccd`，使用椭圆摩擦锥和 `impratio=15` 减少切向数值蠕滑。滑动摩擦仍取估计值 0.6，支撑平面的 `solref` 为 `0.012 1`。手指伺服 `kp=1.25` 沿用 U3。[MuJoCo 多点接触](https://mujoco.readthedocs.io/en/3.3.7/computation/index.html#multiple-contacts) · [MuJoCo 摩擦锥和阻抗比](https://mujoco.readthedocs.io/en/3.3.7/XMLreference.html#option)
- 两块都是自由体。腕部抬升目标为 124 mm，验收使用方块质心实际升高至少 120 mm、持续至少 3 s 并放回平面。

## Unity Play 验收

| 物体 | 保持段最低升高 | 保持时间 / 放下 | 最大转角（闭合至放下） | 抬升和保持中首次失联 |
| --- | ---: | --- | ---: | --- |
| ABS 35 mm | 122.92 mm | 3.30 s / 通过 | 1.013°（8.080 s） | 无 |
| 钢块 37 mm | 121.21 mm | 3.30 s / 通过 | 19.418°（54.860 s） | 无 |

下表的每组数据按拇指、食指、中指排列。接触点计入条件为法向力大于 0.0001 N，点间距离至少 0.25 mm。高度为相对方块质心的世界 Z，逐帧按法向力加权后取保持段中位数。

| 物体 | 保持段法向力范围（N） | 每指接触点数中位数 | 接触跨度中位数（mm） | 接触高度中位数（mm） |
| --- | --- | --- | --- | --- |
| ABS | 4.197–4.212 / 0.724–0.808 / 4.287–4.324 | 5 / 5 / 5 | 6.67 / 1.76 / 2.09 | +0.82 / +0.22 / +0.93 |
| 钢块 | 6.658–7.783 / 0.283–0.868 / 7.194–8.517 | 1 / 1 / 1 | 0 / 0 / 0 | +7.73 / −7.47 / +0.59 |

钢块抬升和保持期间最大转角约 18.04°，三指持续承载，主要在垫缘接触。两个三指试次均完成了抓取流程，四指和五指对照的触发条件未出现。每种材料本次各有一个正式 Play 试次。

两块重新完成了 300,000 步静置，稳定后记录的横向漂移和下沉为 0，平面接触压入约 0.0695 mm。Play 共记录 2,870 帧、60.000 s，服务执行 63,750 个 1 ms 步，0 warning。试验使用空气环境和合成手套帧回放，实物手套验收待做。

## 复现与文件

在工程根目录运行诊断、静置校验及服务。

```powershell
$env:PYTHONPATH = (Resolve-Path -LiteralPath 'Logs/MuJoCo/u1-runtime').Path
& 'D:/软件/Miniconda3/python.exe' -B Sim/MuJoCo/u3_diagnose.py
& 'D:/软件/Miniconda3/python.exe' -B Sim/MuJoCo/u3_scene.py
& 'D:/软件/Miniconda3/python.exe' -B Sim/MuJoCo/u3_bridge.py
```

在 Unity Edit 模式选择 **Tools → Underwater → U3 Verify Grasp Replay in Play**。回放结束后停止服务，运行 `Sim/MuJoCo/u3_media.py`，读取同一轮的回读数据生成报告、录像和时间线。

`Logs/MuJoCo/U3b` 包含 `report.json`、`trace.jsonl`、`wa100_u3b.xml`、两张 Unity 保持截图、60 秒 `u3_trial.avi` 和 `u3_timeline.png`。时间线第一栏是五指法向力和标量和，其后是两块相对平面的升高和相对各自抓取起始姿态的转角。录像以 20 FPS 按实际回读位姿重放 MuJoCo 场景。
