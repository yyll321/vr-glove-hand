# 【ICRA‘2020】DexPilot: Vision Based Teleoperation of Dexterous Robotic Hand-Arm System

## Metadata

- Authors: Ankur Handa, Karl Van Wyk, Wei Yang, Jacky Liang, Yu-Wei Chao, Qian Wan, Stan Birchfield, Nathan Ratliff, Dieter Fox.
- 原文：[arXiv v2，2019](https://arxiv.org/html/1910.03135v2)；[NVIDIA 的 ICRA 2020 出版记录](https://research.nvidia.com/labs/lpr/publication/handa2019dexpilot/)。
- Code / Dataset: 本轮未核对独立可运行的官方代码与数据下载，不填猜测链接。
- Scope / Tags: 异构手重定向、捏合、遥操作。
- Status: METHOD_READ。已核对 VII-A、实验协议与 X 局限；未独立复现实验，图中全部数值尚未逐项复核。读取日期 2026-11-17。

## TL;DR

人手和机器人关节结构不同，逐角复制不足以保留功能性捏合。论文优化指尖关系，并在接近捏合时改变目标距离与权重；机器人运动生成另行处理。

## 毒舌评论

“看起来会捏”可能是投影替操作者补足了接触。作者自己指出这种补偿会影响小物体释放和指步，不能把捏合更紧直接当成完整交互更好。

## Research Question

低成本人手观测，能否驱动结构不同的灵巧手完成实际操作，而不只模仿外观？

## Motivation and Basic Idea

抓取依赖指尖之间的功能关系。把这些关系放进目标函数，比把不同关节强行逐一对应更贴近任务。

## Background

结构差异和输入误差会留下捏合间隙。这里的视觉追踪误差与我们的手套误差不同，不能直接照搬阈值。

## Threat Model / Assumptions

需要两种手的 FK 和一致的局部坐标系；输入能表达目标手势；选定的指尖对应和关节耦合合理。

## Method

论文 VII-A 的目标为：

```text
C(q_h,q_a) = 1/2 Σ_i s(d_i) ||r_i(q_a)-f(d_i) rhat_i(q_h)||²
             + γ ||q_a||²
```

q_h/q_a 为人手/Allegro 角度；r_i 为局部坐标表达的相对向量。s 与 f 随接近捏合而切换。这里的正则是向零位收缩，**不是** AnyTeleop 的上一帧平滑项。

作者使用 SLSQP，以上一解初始化，并对输出低通。不要把论文的捏合投影距离当成 Unity 的碰撞厚度。

## Evaluation

原文采用多种操作任务、两位操作者和连续重复，评价完成时间与成功率；这不等价于在 WA100 上已经验证。

## Key Artifacts

- 图 7 / 表 I：向量与指尖对应，决定目标究竟保留什么。
- VII-A 公式：投影、权重与零位先验。
- 表 II / 图 13：任务协议与结果；X：投影对释放的局限。

## Findings

捏合目标和释放目标存在冲突，必须一起测试。

## Strengths

把“像不像”转化为面向操作的几何目标。

## Limitations

手型、对应、阈值和输入质量会改变效果；论文没有证明任意手型直接适用。

## My Takeaways

【项目推断】保留当前正确通道映射作先验，比较连续接触权重与硬投影；额外报告张手释放延迟。尚未实现这套新优化器。

## Related Papers

[AnyTeleop](ANYTELEOP.md) 的向量目标与时序正则；GeoRT/AnyDexRT 的后续比较入口见 [索引](../PAPERS.md)。

## Open Questions

WA100 的通道与实际关节耦合能支持哪些指尖对应？不使用投影时能否获得同等抓取表现？
