# U3 方块抓取闭环

本页记录两指基线，对应 Git 提交 `01a9f99`。当前复验见 [U3b 三指抓取](U3b_grasp.md)。

## 本次 Play 验收

| 顺序 | 状态 | 结果 |
| --- | --- | --- |
| 1. 方块静置 5 分钟 | 通过 | 先稳定 1 s，随后验证 300,000 个 1 ms 步。两个方块的下沉为 0，横向漂移小于 0.001 mm。平面接触压入约 0.0178 mm，低于 0.1 mm 判定门槛。 |
| 2. 接近、闭合、读取接触力 | 软件回放通过 | 拇指 2.0609 N、中指 2.0610 N，其余三指为 0。接触数为 2。逐指法向力与 MuJoCo 触觉传感器读数一致。Unity 显示位置最大误差约 0.00048 mm。 |
| 3. ABS 抬 12 cm、保持 3 s、放下 | 失败 | 腕部到达 122 mm 行程。ABS 质心最高升 50.594 mm，随后脱离两指并掉回平面。未进入放下流程。 |
| 4. 钢块尝试 | 未执行 | 第 3 关未通过。 |
| 5. 60 s 录像与时间线 | 未生成 | 本次记录在第 3 关结束，共 21.300 仿真秒、1,016 条 Unity 回读帧。 |

Play 使用合成手套帧，经原 HandDriver UDP 接收器和原 WA100 映射驱动 MuJoCo。真实手套仍待试。两块均由 MuJoCo 的自由关节和接触求解推进。在抬升段的 14.620 s 处，腕部上升约 70.6 mm，ABS 上升约 50.6 mm，两指法向力降至 0.721 N 和 0.589 N。14.640 s 两指力归零，14.720 s 方块重新接触平面。这些读数定位了接触丢失时刻，单次试验无法辨别夹持几何、关节偏差与摩擦各自的影响。

## 试验配置

- 使用空气重力环境。ABS 边长 35 mm，质量 44.590 g。钢块边长 37 mm，质量 397.626 g。方块和支撑平面的滑动摩擦系数 0.6 沿用 A3 估计值。夹持接触沿用 A3 的五个指尖代理球。
- 手套映射输出原有六个主动关节角。独立的虚拟腕部导轨负责横移与升降，MuJoCo 以 1 ms 步进。沿用 U2 输入超时判定，超时后锁存腕和手指的位置目标，方块继续受重力与接触作用。
- Unity 的抓取窗口显示 MuJoCo 回传的 11 轴、两个方块位姿与逐指法向接触力。方块的显示对象无有效 Collider 或 Rigidbody。图表的六路是五个指尖读数和标量和。

## 复现与证据

从工程根目录加载 U1 已有的 Python 运行目录，先做静置检查，再启动服务。

```powershell
$env:PYTHONPATH = (Resolve-Path -LiteralPath 'Logs/MuJoCo/u1-runtime').Path
& 'D:/软件/Miniconda3/python.exe' -B Sim/MuJoCo/u3_scene.py
& 'D:/软件/Miniconda3/python.exe' -B Sim/MuJoCo/u3_bridge.py
```

在 Unity 的 Edit 模式选择 **Tools → Underwater → U3 Verify Grasp Replay in Play** 可复验。真手套走现有 HandDriver，进入 Play 后打开 **Tools → Underwater → U3 Grasp Blocks**，选择场景 WA100 并点击接入。窗口的腕部按钮负责接近、抬升与放下，手套负责手指闭合与张开。

本机证据集中在 `Logs/MuJoCo/U3/`。`gate1_static.json` 记录静置统计，`unity_report.json` 记录门槛结果，`trace.jsonl` 保存实际回读轨迹，`service_report.json` 记录步数与 warning，`unity_contact.png` 为接触时的 Unity 截图。只在前四关通过后执行 `u3_media.py`，用已记录的完整物理回读生成 AVI 和力—高度时间线。
