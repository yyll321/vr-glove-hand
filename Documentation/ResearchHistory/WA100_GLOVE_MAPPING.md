# 数据手套映射 WA100 虚拟手问题记录

整理于 2026 年 12 月 14 日，引用的试捏代码版本为 `4e6a06d`。右手套已经可以通过连续映射控制 WA100 靠拢拇食，两套场景均有轻量试件抬升的回放证据。实戴后的双轴独立性、轻触识别和抓取重复性仍待验收。

## 12 月 14 日补充验证

本次把空手指尖合拢与夹持青色试件分开。具体操作见[连续指垫映射与个人标定](../../Sim/MuJoCo/object_bridge.md#空手指尖捏合与拇指独立控制)。下文原记录保留试捏版本的角度与间隙，便于对照。

在 `20261209-131856-paired-fixed-wrist` 中，按原时间顺序向池区物理模型回放 8 段右手数据，每段重新校零。以下统计覆盖每段的整个 `terminal` 阶段。自动辅助用过这些记录调参，结果只能说明已知样本上的行为。个人标定的稳定性与独立佩戴表现仍需另测。

| 段号 | 手套动作标签 | 末节间隙中位数，场景 mm | 末节模拟接触帧占比 |
| --- | --- | ---: | ---: |
| 1 | 捏合 | 0.80 | 75% |
| 2 | 悬停 | 88.12 | 0% |
| 3 | 悬停 | 125.01 | 0% |
| 4 | 捏合 | 0.80 | 100% |
| 5 | 捏合 | 0.80 | 100% |
| 6 | 悬停 | 19.42 | 0% |
| 7 | 悬停 | 22.72 | 0% |
| 8 | 捏合 | 0.80 | 53.6% |

第 5 段在海底复核也得到 0.80 mm 和 100%。用独立于接触算法的指标比较第 5 段末段最后一帧，两枚末节网格最近顶点间距从 `af55c45` 的 25.12 mm 降为 1.24 mm。可查看[本机 MuJoCo 对照图](../../Logs/MuJoCo/ObjectBridge/GlovePrecision/wa100-pinch.png)。最近顶点间距、凸包表面距离和指垫代理间隙分别计算。

现有悬停间距偏差较大，第 1、8 段仍有接触丢失。另查上表未计入的 `reference` 阶段，提示动作均为约 1 cm 悬停，第 5、6 段的模拟接触帧占比分别为 26.4% 和 5.7%。这说明仍可能提前合拢。该阶段缺少独立的真人接触传感器记录。

三段 `focused` 半程复合拇指动作最后 40 帧的目标中位数，三轴均约为对掌 45°、屈伸 45°、食指 0°。两段单独对掌的目标中位数均约 89.95°，其中一段仍伴随约 11.47° 屈伸。原有 6 g 试件第 5 段回放在池区和海底仍分别保持最低抬升约 133.1 mm 和 133.6 mm，保持 3.02 秒。

项目根目录运行以下回归，移除 `--recordings` 可在缺少本机录制时仅做合成测试。结果见[本机回放日志](../../Logs/MuJoCo/ObjectBridge/GlovePrecision/replay.log)。

```powershell
$env:PYTHONPATH = (Resolve-Path 'Logs/MuJoCo/u1-runtime').Path
& 'D:/软件/Miniconda3/python.exe' -B Sim/MuJoCo/verify_glove_precision.py --recordings
```

下一轮实戴请在平腕和倾腕下各做 5 次单独对掌、单独屈伸、复合动作、悬停、轻触和释放。校正后另录测试动作，保留真实接触参照。分别检查是否误带食指、是否过早合拢、保持是否中断、松开是否及时。若两种姿态的角度读数重合，优先增加指腹触点观测。

## 数据链路和显示一致性

连续映射预览使用 **HandDriver → Unity UDP 5555 → MuJoCo UDP 5560 → Unity 显示**。5555 由 Unity 接收同一角色的手套角度，MuJoCo 根据这些角度和腕位姿生成六路主动目标，以 1 ms 步长求解 11 轴实际角度与物体接触。Unity 以约 50 Hz 接收实际状态，腕位姿仍由 Unity 提供。项目也有独立接收 5555 的排查模式，运行时由一个进程使用该接收口。导入 `profile.json` 后的旧 Unity 标定和「试用连续指垫映射（MuJoCo）」是两条入口，连续模式需要勾选并同步。显示面板可区分目标角、显示角和捏合进度。 [运行方式](../../Sim/MuJoCo/object_bridge.md)

| 问题 | 处理与验证 |
| --- | --- |
| 首帧误当零位，缺失通道或其他角色报文导致跳动 | **已修复并做过软件验证。** 旧基线从同一角色的一份完整帧取角度。启动时给定的 31° 弯曲保持为 31°，其他角色的包或缺失参数的包进入时保持关节状态。 [早期 HandDriver 对照](../HandDriver一致映射与沙层指痕.md) |
| 四指分节叠加、负向屈曲读反，腕部移动时拇指跳动 | **已修复并做过软件验证。** 近节和远节各使用对应通道，中指与无名指的通道身份经对照确认。按手套的负角输入修正屈曲方向，拇指根的早期双轴实现改用串联铰链并通过随腕移动检查。提交 `1dea14e`、`905e595`、`5c40421`。 [项目历史](README.md) |
| 对掌行程被 Unity 的 ±45° 截断，显示轴有符号差异 | **限位和显示换算已修复。** 两套手的 `Thumb_J1_Yaw` 改为 −89.95438° 至 0°。厂商全握姿态对照的最大误差从约 30° 降到约 0.000008°。MuJoCo 回到 Unity 时，对掌与拇指远节取负。共享显示将 `Thumb_J1_Pitch` 标为未映射并固定在 0°，静置 30 秒的两个场景显示均无漂移。 [限位验证](../../Sim/MuJoCo/A1b_summary.md) [显示验证](../../Sim/MuJoCo/U1_unity_display.md) |
| 同一手势在 Unity 旧链路与 MuJoCo 的关节角不一致 | **两侧显示一致，旧新链路的 2° 总门槛未过。** U2 的回包角与 Unity 显示读回最大差小于 0.000020°。旧链路历史实采回放最大差 11.84°，软件全握最大差 25.28°。前者涉及旧远节独立控制与现有 1:1 耦合，后者还有防穿模提前停住。 [U2 分项结果](../../Sim/MuJoCo/U2_glove_loop.md) |
| 输入或回包中断，以及延迟的起点容易混淆 | **超时保持已验证。** 在共享链路中，输入超过 200 ms 未更新会保持手指姿态，回包超时会保持最后显示状态。U2 测得 p50 20.10 ms、p99 89.73 ms，计时从本机收到 HandDriver UDP 到 Unity 应用关节显示。穿戴设备采样到屏幕的完整时延仍待实测。 [U2 时延与断连](../../Sim/MuJoCo/U2_glove_loop.md) [试捏 UDP 回包](../../Logs/MuJoCo/ObjectBridge/PinchTrial/udp_report.json) |

## 拇指与四指映射

- **握拳时只有半程，旧映射问题已定位。** 三次空中握拳共记录 920 帧，手套数据未过期。Closure 峰值约 0.851，拇指对掌目标与实测峰值均为 0°，食指、中指、无名指目标已达到约 80°。保持段的目标与实测吻合。结果将这批动作的主要瓶颈定位到对掌目标和闭合输入，Closure 本身是多个关节按带符号闭合端点归一后的均值。 [三次握拳](../../Logs/MuJoCo/ObjectBridge/FistRange/Long/fist_report.json)
- **`r3` 对掌输入的符号错误已复现并修正。** A–D 重采时，单独对掌阶段的 `r3` 为 −35.0° 至 −9.1°，旧式 `clip(-r3, -89.95438, 0)` 把整段截成 0°。早期 Unity 试验改用 `clip((r3 - r3_neutral) × gain, -89.95438, 0)`，再试过张手 5 秒取中位数、最大对掌 5 秒取最小值来估计增益。一次标定得中立 +25°、最小 −35°、增益 1.499，回读零位为 0°。同一轮 A–D 的独立对掌只到 −70.76°，张手也有越界样本，整套动作门槛未通过。早期 74 项加一项对掌公式的 75 项软件回归通过。 [原通道诊断](../../Logs/MuJoCo/ObjectBridge/OppositionChannels/RedoAD/stage1_2_report.json) [跨度标定与实戴记录](../../Logs/MuJoCo/ObjectBridge/OppositionSpanCalibration/acceptance.json)
- **两个拇指自由度的串动已有补偿，组合动作仍是难点。** 单通道增益无法吸收屈伸带来的对掌读数变化。同一组拇指五通道值在历史记录中曾同时出现于「单独对掌」和「复合拇指动作」。一轮实戴短测中，单独弯指可到约 53.7° 且对掌接近 0°，但组合动作没有确认两轴同时到位。后续用单独伸屈、单独对掌和组合参考拟合，减去观察到的串扰，再按实测对掌跨度展宽。在拟合所用的两段对掌保持中，目标中位数从约 36–37° 提到 89.95°，两段纯屈曲的对掌目标中位数从 16.8°、30.7° 降到约 0°。独立实戴复测的组合动作和跨腕角重复性仍待确认。 [单轮实戴](../../Logs/MuJoCo/ObjectBridge/ThumbAxisDecoupling/Live/live_report.json) [串扰回放](../../Logs/MuJoCo/ObjectBridge/ThumbAxisDecoupling/replay_report.json) [行程拟合](../../Logs/MuJoCo/ObjectBridge/GloveAnchorsLive/20261210-thumb-mount-retarget/opposition_range_report.json)
- **靠近指尖时反向张开、交叉手指才容易触发，行为已改善。** 旧预览需要较明显的协同输入，部分轨迹在食指轻伸后撤掉捏合引导。更新后的算法从拇食共同运动估计连续闭合量，保留短暂回弹时的闭合进度，检测到参与指持续张开才释放。用原有单独弯拇指记录扣除食指串扰，有一组误触发的末段捏合进度由 100% 降到 0%。组合握拳回放可继续合拢中指、无名指和小指。佩戴者在 12 月 10 日反馈捏合和握拳明显改善，仍希望拇指末段更贴近掌心。 [改动记录 `da8011e`](../../Sim/MuJoCo/continuous_retarget.py) [回放证据](../../Logs/MuJoCo/ObjectBridge/ThumbMountRetarget/report.json)

## 鼠标锚点、手套识别与采集

**鼠标拇食锚点已验证几何可达。** 早期固定姿态取对掌、屈伸、食指约 79.7°、39.7°、64.44°。Unity Play 的池区和海底可见指尖间隙均约 0.74 mm。这个姿态可用来检查装配和运动范围，手套连续映射由实时通道推算目标。 [鼠标预览软件验证](../../Logs/MuJoCo/ObjectBridge/IndexPinchAnchor/unity_preview.json)

![鼠标拇食锚点使用的 CAD 捏姿](Evidence/WA100GloveMapping/index-pinch.png)

图 1　早期拇食锚点的 CAD 姿态渲染。

**手套自动判定轻触仍未启用。** 首版标定遇到「四指张开与合拢样本距离太近」，一轮的四指闭合特征均值在张开、合拢两组约为 0.116、0.108。单拇指动作也会改变部分四指输入。延长提示到 7 秒，并按操作说明排除动作标签或腕角不可靠的片段。固定手腕补采 4 对轻触／悬停，使用约 1 cm 悬停参考做整对留出时，仅 1/4 对同时达到检测率与误触发门槛。输入中有对掌信息，轻触与近距离悬停的可靠区分仍缺独立实测证据。已有右手标定允许连续角度输出，自动锚点保持关闭。拇指对中指及其他手指的锚点尚未验收。 [首轮输入诊断](../../Logs/MuJoCo/ObjectBridge/ThumbRetargetRun/input_diagnosis.json) [固定腕配对验证](../../Logs/MuJoCo/ObjectBridge/GloveAnchorsLive/20261209-131856-paired-fixed-wrist/paired_validation.json)

佩戴者报告真人指尖靠近时，HandDriver 的人手预览仍留明显间距。项目用 HandDriver UDP 输出的角度做适配，独立调试脚本也能转发六轴目标。厂商原生量程、更底层的传感数据接口和在 HandDriver 内部替换发包的方式仍待核实。现有项目侧数据可以分析对掌行程、通道耦合与部分饱和。 [原生量程核对](../../Logs/MuJoCo/ObjectBridge/OppositionChannels/RedoAD/stage1_2_report.json) [项目侧适配入口](../../Sim/MuJoCo/handdriver_mujoco.py)

## 手的安装位置和指尖对齐

- **Unity 与 MuJoCo 的整体指尖错位已修复。** 早期同帧比较的是两边远节原点，各指最大偏差约 131–164 mm。将掌壳碰撞组和后端安装法兰按视觉位置平移后，新 Play 同帧最大误差为池区 1.28 mm、海底 1.54 mm，掌壳可见网格与碰撞包围盒边界差约 0 mm，两区各通过 74 项遥操作回归。 [对齐前](../../Logs/MuJoCo/ObjectBridge/TipAlignment5s/tip_alignment_report.json) [池区结果](../../Logs/MuJoCo/ObjectBridge/Flange626/report.json) [海底结果](../../Logs/MuJoCo/ObjectBridge/Flange626Seabed/alignment_report.json)
- **连续模式的拇指根挂载已移回 CAD 安装点。** 旧座在两区均沿腕部方向偏约 12.47 mm、向掌外偏约 4.69 mm，以上是缩放前的局部尺寸。新模式用 CAD `Thumb_J1` 原点，Unity 显示取同一 MuJoCo 帧的根位置。 [拇指挂载核对](../../Logs/MuJoCo/ObjectBridge/ThumbMountRetarget/report.json)

![同一腕姿及角度下的拇指根安装前后](Evidence/WA100GloveMapping/thumb-mount-before-after.png)

图 2　左边为旧挂载，右边为 CAD 挂载。从正面和侧面看拇指根与掌壳开口的关系。

- **捏合末段的拇食对齐有改善。** `4e6a06d` 在捏合进度超过 75% 时，把对掌、屈伸和食指目标连续转向 86°、28.5°、58°。场景尺寸下两指尖测点的横向错位从 25.1 mm 降为 11.3 mm，空手末段的两末节凸包最短间隙从 28.1 mm 降为 21.8 mm。横向错位衡量两指相对偏心，抓取时另看指垫到物体的距离与接触力。 [终点几何和回放](../../Logs/MuJoCo/ObjectBridge/PinchTrial/report.json)

## 抓取验证与保留的失败试验

| 工况 | 观测结果 |
| --- | --- |
| 35 mm ABS，旧六轴与腕轨迹回放 | 对齐前最高抬升 31.05 mm，对向接触且抬升超过 5 mm 持续 0.78 s。把同一轨迹用于修正法兰后的场景，五指法向力均为 0 N，抬升 0 mm。 [同轨迹对照](../../Logs/MuJoCo/ObjectBridge/Flange626Seabed/abs_replay_report.json) |
| 35 mm ABS，早期实际佩戴 | 静止方块的 Unity 与 MuJoCo 位姿门检通过。三次预约中一次无有效操作、一次有效试验失败、一次取消。有效试验仅中指接触峰值 3.29 N，拇指对掌在闭合采样时约 0°，保持 0 s。 [实戴记录](../../Logs/MuJoCo/ObjectBridge/LiveABS/live_abs_report.json) |
| 青色 6 g 试件，旧手套样本与预设腕轨迹 | 夹持处厚约 46 mm。相同手套动作样本在池区和海底的保持段最低抬升分别为 133.1 和 133.6 mm，各保持 3.02 s，相对滑移约 2.7 与 3.0 mm。两指在保持段均有接触力。池区的另一段手套样本和直接六轴指令对照都发生失稳。 [试件报告](../../Logs/MuJoCo/ObjectBridge/PinchTrial/report.json) |

![35 毫米 ABS 同轨迹回放中的接触力和高度](Evidence/WA100GloveMapping/abs-contact-timeline.png)

图 3　35 mm ABS 回放。旧摆放有短抬升，修正安装后沿旧腕轨迹没有接触。

![用已采集的手套数据回放拇食夹取青色试件](Evidence/WA100GloveMapping/pinch-trial.png)

图 4　池区轻量试件的 MuJoCo 回放，依次为张手、对指接触和抬升。两指力与高度均从 MuJoCo 状态读出。

## 尚未验收的项目

| 项目 | 需要补的证据 |
| --- | --- |
| 实戴拇指两轴与极限开口 | 用当前连续映射测只对掌、只屈伸、四指合拢和合拢加对掌。记录六轴目标、实际角与拇食／拇中最小开口，确认两轴能在组合时同步到位。 |
| Pitch 展开外观 | U1 的 0° 展开特写仍可见拇指根轴座和掌壳开口。0° 作为外观中位的取舍待裁决。 [U1 外观记录](../../Logs/MuJoCo/U1/Play/visual_review.md) |
| 轻触自动锚点与其他对指 | 在独立批次用真人指尖轻触和近悬停作对照，核查腕角变化、误触发及漏检。仍需实际指尖接触的独立参照和拇中等新动作验证。 |
| 试件、方块和软体抓取 | 当前 6 g 试件缺实际佩戴复测。早期 80 mm 方块全包裹因动作门槛失败暂停，试验数为 0。软体物体的接触、变形和滑脱仍需实际操作记录。 [80 mm 门检](../../Logs/MuJoCo/ObjectBridge/ThumbRetargetFivePose/acceptance.json) |
| 链路泛化与完整时延 | 六手势实戴重复性、旧新链路 11 轴最大差小于 2°、以及手套采样到画面显示的 p50/p99 仍待验证。历史回放和当前连续映射均以已有右手套数据为依据。 [U2 原验收](../../Sim/MuJoCo/U2_glove_loop.md) |

图 1–4 随仓库保存。`Logs/` 链接用于定位本机原始报告。
