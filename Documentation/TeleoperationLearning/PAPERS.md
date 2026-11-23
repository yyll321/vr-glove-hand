# 遥操作与异构手映射：第一批 22 篇阅读索引

检索/核对日期：2026-11-17。只把作者、会议、出版方、arXiv 原始页面作为依据。年份取论文/预印本年份，不取搜索引擎的抓取日期。这里是有优先级的候选库，**不是 22 篇全部精读完成**。

状态：`方法核对`=本轮已读相关方法段；`摘要核对`=仅核对元信息及摘要；`出版记录核对`=只核对作者原始出版目录。后两者需要继续读原文后才能据此写实验结论。

## 手套—WA100 异构映射

| 编号 | 原文 | 年份/状态 | 本项目要追问的问题 |
| --- | --- | --- | --- |
| H1 | [DexPilot: Vision Based Teleoperation of Dexterous Robotic Hand-Arm System](https://arxiv.org/abs/1910.03135) | 2019 预印本 / ICRA 2020；方法与局限核对；[笔记](notes/DEXPILOT.md) | 指尖相对向量和捏合投影如何改变精细抓取？投影会不会妨碍张手释放？ |
| H2 | [DexMV: Imitation Learning for Dexterous Manipulation from Human Videos](https://arxiv.org/abs/2108.05877) | 2021 预印本；摘要核对 | 手的关节不同，哪些关键点/向量比逐关节复制更适合迁移？ |
| H3 | [AnyTeleop: A General Vision-Based Dexterous Robot Arm-Hand Teleoperation System](https://arxiv.org/abs/2307.04577) | RSS 2023；方法与实验配置核对；[笔记](notes/ANYTELEOP.md) | 手部重定向与机械臂运动生成如何分层？ |
| H4 | [DexCap: Scalable and Portable Mocap Data Collection System for Dexterous Manipulation](https://arxiv.org/abs/2403.07788) | 2024；摘要核对 | 手指与腕位姿分别如何测量，哪些误差来自输入设备而非映射？ |
| H5 | [Geometric Retargeting: A Principled, Ultrafast Neural Hand Retargeting Algorithm](https://arxiv.org/abs/2503.07541) | 2025；摘要核对 | 几何目标、捏合对应、自碰撞如何影响训练后的映射？离线训练的成本是什么？ |
| H6 | [DexFlow: A Unified Approach for Dexterous Hand Pose Retargeting and Interaction](https://arxiv.org/abs/2505.01083) | 2025；摘要核对 | 时序一致性和接触图能否改善手—物交互？离线数据方法能否用于在线遥操作需另测。 |
| H7 | [Robotic Telekinesis: Learning a Robotic Hand Imitator by Watching Humans on Youtube](https://arxiv.org/abs/2202.10448) | 2022；摘要核对 | 人手数据与机器人结构差异如何通过学习处理？与可解释优化相比牺牲什么？ |
| H8 | [AnyDexRT: Calibration-Efficient Dexterous Hand Retargeting with Few-Shot Human Guidance](https://arxiv.org/abs/2607.08341) | 2026；v2 2026-11-05；摘要核对 | 少量人为标定能否改善 WA100 的关键捏合姿态？需要什么训练数据？ |
| H9 | [C2Dex: Contact-Consistent Reconstruction and Retargeting for Dexterous Manipulation from Monocular Video](https://k-jie.github.io/C2Dex/) | 年份/会议 TBD；作者项目页摘要核对 | 接触关系能否跨手型保持？单目重建误差与我们手套数据的差别是什么？ |

## 手柄位姿—机械臂末端与遥操作系统

| 编号 | 原文 | 年份/状态 | 本项目要借鉴什么 |
| --- | --- | --- | --- |
| A1 | [Holo-Dex: Teaching Dexterity with Immersive Mixed Reality](https://arxiv.org/abs/2210.06463) | 2022；摘要核对 | 沉浸界面、手部遥操作和任务数据采集的组织方式 |
| A2 | [OPEN TEACH: A Versatile Teleoperation System for Robotic Manipulation](https://arxiv.org/abs/2403.07870) | 2024；摘要核对 | VR 输入、不同机器人支持、交互界面与任务评价 |
| A3 | [Bunny-VisionPro: Real-Time Bimanual Dexterous Teleoperation for Imitation Learning](https://arxiv.org/abs/2407.03162) | 2024；摘要与作者代码页核对 | 实时遥操作中的碰撞与奇异性处理；头显型号与我们不同，不能照搬设备接口 |
| A4 | [DROID: A Large-Scale In-The-Wild Robot Manipulation Dataset](https://arxiv.org/abs/2403.12945) | 2024；摘要核对 | 示教记录、操作多样性和数据协议；它不是灵巧手映射算法基准 |
| A5 | [RMPflow: A Computational Graph for Automatic Motion Policy Generation](https://arxiv.org/abs/1811.07049) | 2018 预印本；摘要核对 | 多任务与障碍行为的组合；不能把稳定性条件理解为任意遥操作轨迹保证 |
| A6 | [Introduction to Inverse Kinematics with Jacobian Transpose, Pseudoinverse and Damped Least Squares Methods](https://math.ucsd.edu/~sbuss/ResearchWeb/ikmethods/iksurvey.pdf) | Buss 技术报告；所核对版本 2009-10-07；引言/方法概览 | 学会雅可比、奇异值与 DLS，再读更复杂运动生成 |

## 抖动、偏置与漂移

| 编号 | 原文 | 年份/状态 | 使用条件 |
| --- | --- | --- | --- |
| F1 | [1€ Filter: A Simple Speed-based Low-pass Filter for Noisy Input in Interactive Systems](https://gery.casiez.net/1euro/) | CHI 2012；作者算法/调参说明已读，论文实验待细读 | 先比较噪声与滞后；不是长期漂移校正器 |
| F2 | [A New Approach to Linear Filtering and Prediction Problems](https://www.cs.unc.edu/~welch/kalman/media/pdf/Kalman1960.pdf) | Kalman 1960；摘要/原文首页核对 | 必须定义状态、观测、运动模型和噪声协方差 |
| F3 | [Nonlinear Complementary Filters on the Special Orthogonal Group](https://ieeexplore.ieee.org/document/4608934) | Mahony、Hamel、Pflimlin，2008；摘要核对 | 需要适用的 IMU 观测；研究姿态与陀螺偏置 |
| F4 | [An Efficient Orientation Filter for Inertial and Inertial/Magnetic Sensor Arrays](https://x-io.co.uk/downloads/madgwick_internal_report.pdf) | Madgwick 2010 技术报告；摘要核对 | IMU/MARG 原始数据融合；不能直接替代 PICO 的应用层位置映射 |

## 接触、约束与物理仿真

| 编号 | 原文 | 年份/状态 | 与 Unity 的关系 |
| --- | --- | --- | --- |
| C1 | [XPBD: Position-Based Simulation of Compliant Constrained Dynamics](https://mmacklin.com/xpbd.pdf) | MIG 2016；摘要核对 | 学习柔顺约束与时间步；不是加一个 Rigidbody 就自动得到 XPBD |
| C2 | [Small Steps in Physics Simulation](https://mmacklin.com/smallsteps.pdf) | SCA 2019；摘要核对 | 比较子步与迭代数；论文结论不能直接等同于当前 PhysX 配置的收益 |
| C3 | [Detailed Rigid Body Simulation with Extended Position Based Dynamics](https://matthias-research.github.io/pages/publications/publications.html) | SCA 2020；作者出版记录核对；PDF 过大未完整获取 | 后续学习刚体接触、摩擦和关节；本轮未据它宣称已实现物理抓持 |

## 实现与官方文档（另计，不混入论文数量）

- [dex-retargeting 官方代码](https://github.com/dexsuite/dex-retargeting)：作为离线比较实现入口，固定版本后再比较；没有安装或接入当前 Unity 控制链。
- [BunnyVisionPro 作者文档](https://dingry.github.io/BunnyVisionPro/)：参考初始化与组件分工。
- [Unity 2022.3 ComputePenetration](https://docs.unity3d.com/2022.3/Documentation/ScriptReference/Physics.ComputePenetration.html)、[SyncTransforms](https://docs.unity3d.com/2022.3/Documentation/ScriptReference/Physics.SyncTransforms.html)、[jointPosition](https://docs.unity3d.com/2022.3/Documentation/ScriptReference/ArticulationBody-jointPosition.html)。

建议先后顺序：H1/H3 → F1 → A6 → A3/A2 → H2/H5/H8/H6 → F2/F3/F4 → C1/C2/C3。其余作对照，不要求先读完所有论文才能开始实验。

继续检索用词：`dexterous hand retargeting contact-aware glove calibration`、`clutched relative pose teleoperation task space TCP`、`constrained differential inverse kinematics singularity`、`adaptive filtering jitter latency bias drift`、`physics-based virtual hand grasping nonpenetration friction`。每次新增条目记录来源、版本、状态及与 WA100 的适用差异。
