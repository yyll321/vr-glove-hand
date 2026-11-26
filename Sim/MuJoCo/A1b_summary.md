# WA100 A1b 验收摘要

- MJCF 的 11 轴逐一使用 URDF `1.57 rad`。厂商 Grasp 六路命令维持 75°、50°、60°、90°、90°、90°，其中 90° 命令实际停在 89.954°。[限位来源](limit_source.md)
- Unity 两套手的 `Thumb_J1_Yaw` 改为 −89.95438° 至 0°。临时副本与正式场景的全握对照均从 **30.000005°** 降至 **0.00000845°**。Pitch 保留两种备选。原场景备份在 `Logs/MuJoCo/WA100-limit-before.unity.bak`。[补丁与对照](unity_limit_patch.md)
- 姿态使用 `vendor_grasp` 插值，半握六路为 37.5°、25°、30°、45°、45°、45°，单独的 `grasp` 使用 `uniform(60)`。[姿态函数](poses.py) · [半握图](poses/half.png)
- CAD 质量维持 **0.8727 kg**。完整质量条件估计为 **1.243 kg**，区间 **1.176–1.400 kg**，区间上端高于厂商 1.25 kg 上限。灵敏度主图在 1.248 kg 点最大等效电流约 **0.041 A**。[质量预算](mass_budget.json) · [双面板图](mass_sensitivity.png)
- 0.010 N·m 摩擦下跑完 **5000 步**，无 NaN 或警告。耦合残差 **0.163°**，最大阶段末误差 **0.671°**。[摩擦与阻尼](friction_damping.md)

## 报告状态

`total_mass` 从 `fail` 改为 `provisional`，`unity_pose_alignment` 从 `fail` 改为 `pass`。新增的 `unity_limit_patch_verification` 为 `pass`，两个场景的路径、SHA256 和前后结果均在报告中。5000 步回归保持 `pass`，1.0° 跟踪门槛保留。[完整报告](report.json)

## 待测与后续

1. 确认实物版本，称整手并核对 CAD 已覆盖的部件，再更新质量预算。
2. 实测关节静摩擦、动摩擦和阻尼。向厂商确认 5 A 的定义，并测定输出端 `Kt_N`。
3. 裁决 Unity Pitch 的 A/B 方案，实测指节传动比与对掌行程。用 `control_at_percent` 生成下一轮阶跃输入。
