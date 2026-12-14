# 水下遥操作项目演进与论文证据

以 `UnderwaterRadarSurveyEditable.unity` 的水池、海底两区为当前版本。初始现场需求、修改决策和助手当时给出的结果可以按 [聊天索引](CHAT_INDEX.md) 追溯。10 月 28 日以前的代码变更同时保留在 Git 提交历史。11 月在旧机工作区继续完成的代码和场景以迁移快照为准。

手套对掌、捏合、安装对齐与实戴验收的记录见 [数据手套映射 WA100 虚拟手问题记录](WA100_GLOVE_MAPPING.md)。

| 阶段 | 实现与算法 | 代码及验证入口 |
|---|---|---|
| 数据手套与 WA100 | UdexReal 通过 UDP 5555 输入，逐通道核对符号和远端耦合。保留双轴拇指枢轴与零位，对负屈曲、Grip 下移时的拇指角跳动、抓持期间继续弯曲分别回归。 | [手套接入](../../HANDDRIVER_UNITY_SETUP.md)、[HandDriver 一致映射与沙层指痕](../HandDriver一致映射与沙层指痕.md)、[负角度结果](../HAND_SCENE_REPAIR_VALIDATION.json)。提交 `1dea14e`、`905e595`、`5c40421`。 |
| 水下系统基线与水动力 | 两区配置水体光学、焦散、悬浮物、声景、波浪、运动控制。分解 ROV 在相对流速下的阻力、浮力及力矩，场景流场与运动相互作用。几何雷达用可查询的障碍几何，另有声学回波路径和独立控制，便于区分测量含义。 | [水下基线](../../UNDERWATER_BASELINE.md)、[水动力](../../UNDERWATER_PHYSICS.md)、[流场交互](../../UNDERWATER_FLOW_INTERACTION.md)、[雷达验收](../雷达使用与验收指南.md)。提交 `9fc1960`、`4c89521`、`7eb59a3`。 |
| 遥操作、沙台与抓取 | DLS/雅可比控制、滤波、Grip 离合位置参考、精细与粗调用位置/速度映射。后续任务验收在两区固定位置模式并将控制点设为掌心。可变形沙面记录压入／指痕，硬台承托，目标抓取、运输、释放及多视角用于重复任务。当前成功抓持使用包络判定后的附着。 | [混合遥操作](../混合遥操作与沙中包络抓取.md)、[精细遥操作与释放](../精细遥操作与自然释放.md)、[抓取任务](../抓取任务与多视角操作指南.md)、[任务一验收](../TeleoperationLearning/TASK1_ACCEPTANCE.md)。提交 `27701b6`、`9877f5d`、`57dbe15`、`d71e131`。 |
| 双画面与头显构建 | 卡口附近增加后方手腕相机。双区域面板呈现原视角与后视角，构建脚本保留 ARM64 PICO 路径并处理 Assimp 插件筛选。 | [PICO 双画面与 APK](../PICO后方抓取双画面与APK.md)、[APK 构建和校验](Evidence/android-artifact.json)、[后视角结果](Evidence/rear-camera.json)。 |
| 临场感与动作—感知闭环 | 在统一采样时刻计算接触、压力代理、接触面积、压入深度、相对速度和阻力变化等量。将同源驱动经带宽及阈值映射至视觉压痕/扰动、合成音频及手柄振动。统一序号与时间戳可做同步与延迟条件对照。水下悬沙、余流和自然声景以及无接触的机械音频各有独立入口。 | [动作—感知主循环](../../Assets/Underwater/Runtime/UnderwaterActionPerceptionLoop.cs)、[水动力感官代理](../../Assets/Underwater/Runtime/UnderwaterSensoryHydrodynamics.cs)、[机械音频](../../Assets/Underwater/Runtime/UnderwaterMotionAudio.cs)、[闭环数值回归](Evidence/action-perception.json)、[安装拟合与音频](Evidence/mount-audio.json)。 |
| 11 月 17 日穿透与轨迹修复 | 掌心 TCP 统一雅可比、误差和量测。加速度过渡使用耦合插值并拒绝增大任务误差的候选。碰撞掩码补上目标层，抓持时保留软件接触检查，加上多关节组合预测。 | [任务一软件结果](../TeleoperationLearning/VALIDATION.json)显示 74 项通过，未进行连续三轮真实佩戴验收。[方法对照计划](../TeleoperationLearning/RETARGETING_RESEARCH.md)。 |
| 3DGS、NeRF 与研究网站 | 在重建独立场景展示合成水下数据。3DGS 使用嵌入包和项目的渲染入口，NeRF 使用离线烘焙体积；真实水下数据训练另走 Nerfstudio。网站用于论文追踪和条件对照。 | [重建与训练](../../RECONSTRUCTION_TRAINING.md)、[下一步训练](../../RECONSTRUCTION_NEXT_STEPS.md)、[研究网站源码](../../ResearchSites/presence-lab)、[论文索引](../TeleoperationLearning/PAPERS.md)。 |

## 论文可引用与待补实验

- 软件回归支持描述掌心控制点与接触护卫的实现和合成测试结果。真实佩戴成功率、轨迹误差、不同用户的一致性需按任务协议重新记录。
- 现有触觉输出为 PICO 手柄振动，力学量是模型或代理输入。需要测实际振动和音频起始时刻，才能报告端到端时延和跨模态同步。执行器级连续力反馈不在当前设备能力范围。
- 佩戴者后来确认两条声音可听见。此前报告未听见或时间戳无效的试验保持原始记录，在音频增益或延迟对照中排除。证据见 [现场听感确认](Evidence/wearer-audio.json) 和 [历史试验审计](Evidence/audio-trial-audit.json)。
- 3DGS/NeRF 样例支持验证导入与渲染流程。真实水下重建质量、尺度准确性、不同 GPU 或头显上帧率、用户主观临场感提升分别报告。
- 论文方法章节可以沿「水下环境与任务 → 掌心遥操作和手指映射 → 接触状态与同源反馈 → A/B 条件与测量」组织。对照方案、设备和数据采集还需在新机佩戴验收后锁定。
