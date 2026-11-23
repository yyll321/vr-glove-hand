# 【RSS‘2023】AnyTeleop: A General Vision-Based Dexterous Robot Arm-Hand Teleoperation System

## Metadata

- Authors: Yuzhe Qin, Wei Yang, Binghao Huang, Karl Van Wyk, Hao Su, Xiaolong Wang, Yu-Wei Chao, Dieter Fox.
- 原文：[arXiv v3，2024-05-16 修订](https://arxiv.org/html/2307.04577v3)；会议 RSS 2023。
- Code: [当前 dex-retargeting 维护库](https://github.com/dexsuite/dex-retargeting)，不是已锁定的论文复现版本。
- Scope / Tags: 通用重定向、运动生成、模块化遥操作。
- Status: METHOD_READ。核对 IV-C/IV-D、系统开销、实验配置与失效模式；没有复现，也没有逐项复核所有图表。读取日期 2026-11-17。

## TL;DR

手部重定向与机械臂运动生成分开：前者保留人手向量，后者生成受关节与碰撞限制的运动。系统通用性也依赖清楚的模块接口。

## 毒舌评论

加上“通用”不会自动获得实时性。原文报告的重定向时间存在波动，并明确指出同机运行全部模块时难以达到期望运动生成吞吐；在 Unity 里接个优化器就宣布稳定，证据还差很远。

## Research Question

能否让同一遥操作框架支持多种手臂、灵巧手与仿真/实物环境？

## Motivation and Basic Idea

设备绑定过深会妨碍迁移。用运动学模型、明确对应和分层接口表达任务，再分别解决重定向与可执行运动。

## Background

关节范围、手型和环境不同；目标手势合理并不代表机械臂路径可执行。

## Threat Model / Assumptions

需要机器人模型、手指对应和可用的输入。跨形态对应仍可能需要人为指定；视觉失效仍需暂停/重检测。

## Method

IV-C 式 (1)：

```text
min_qt Σ_i ||α v_t^i - f_i(q_t)||² + β ||q_t-q_(t-1)||²
s.t. q_l ≤ q_t ≤ q_u
```

v 是人手关键点向量，f 是机器人 FK 向量。α 补偿尺寸，β 抑制帧间变化。**这个手部目标没有单独写出手—物非穿透或真实摩擦约束。**

IV-D 另用 cuRobo 处理机械臂运动生成。本项目此次修复仍使用已有 DLS，未集成 cuRobo，也未声称完整复现 AnyTeleop。

## Evaluation

论文分别评价模块开销、实物任务和仿真示教效果；不同部分不能混成一个控制成功率。我们应同样分别记录输入、求解、物理与佩戴结果。

## Key Artifacts

- 式 (1)：向量匹配与时序项。
- 系统图：模块边界。
- Profiling 表 II 与 VI-A：平均开销不等于始终达到目标频率。
- VIII：快速动作丢追踪及自遮挡失效。

## Findings

良好重定向、可执行轨迹与实时吞吐是三个独立验证问题。

## Strengths

模型与模块接口便于比较、迁移和定位故障。

## Limitations

对应与输入质量仍关键，计算预算仍有限；论文测试不直接覆盖 WA100 与 Unity 当前接触实现。

## My Takeaways

【项目推断】把手套意图、物理接受指节、掌心目标、实际掌心和接触拒绝分别记录；先离线比较向量目标，再评估实时预算。

## Related Papers

[DexPilot](DEXPILOT.md) 偏重精细捏合；Bunny-VisionPro/OpenTeach 提供 VR 系统比较入口，见 [索引](../PAPERS.md)。

## Open Questions

WA100 上哪些对应向量最有用？帧间平滑改善多少抖动、增加多少释放延迟？
