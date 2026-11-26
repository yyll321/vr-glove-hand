# WA100 质量灵敏度

计算使用固定腕座、空载的 `full` 关键帧和零关节速度。四档质量为 0.873、1.05、1.248、1.30 kg。每档独立加载模型，在内存中缩放后从 `qfrc_bias` 读取 11 轴静态重力矩绝对值。1.30 kg 是灵敏度试算点。质量与惯量按同一比例缩放，采用几何相似假设的同尺寸特例。形状、尺寸、质心和相对质量分布固定，等效密度随比例改变。[MuJoCo 质量缩放](https://mujoco.readthedocs.io/en/3.3.7/APIreference/APIfunctions.html#mj-settotalmass)

## 输出端力矩常数假设

按指节 30 mm 和单指力 10 N 估算，关节力矩约为 `10 × 0.03 = 0.30 N·m`。若厂商 5 A 是整手供电，假设六个电机均分，每路约 `5 / 6 = 0.83 A`。由此 `Kt_N = 0.30 / 0.83 ≈ 0.36 N·m/A`，主图取 **0.35 N·m/A**。反算 `0.35 × 0.83 ≈ 0.29 N·m`，对应约 **9.7 N**，与官网 10 N 指标接近。这是量级推导，实际总线电流与电机电流的关系还需驱动数据。[WA100 厂商规格](https://www.heymanbot.com/wa100.html)

在整手 5 A 的同一假设下，若用 0.10 N·m/A，要达到 0.30 N·m 则每台电机约需 3 A，六台合计 18 A，为 5 A 的 3.6 倍。若厂商 5 A 指单电机电流，则 Kt_N 可低至 0.10，本图以整手 5 A 为标称假设。

## 计算与复跑

CSV 的 `I_idle_est_A = |tau_g| / Kt_N` 表示抗重力的等效电流。耦合轴没有单独电机，CSV 中的数值用于比较力矩量级。曲线分别取主动轴与耦合轴中的最大值。电流面板标出整手均分参考 **0.83 A**，并标注 **1.248 kg** 时的最大等效电流。

- `python mass_sensitivity.py --kt-n 0.35` 生成 [主 CSV](mass_sensitivity.csv) 和 [双面板图](mass_sensitivity.png)。
- `python mass_sensitivity.py --kt-n 0.10 --no-plot` 生成 [对照 CSV](mass_sensitivity_kt010.csv)。

CSV 开头的 `#` 行记录假设，下方各有 44 行数据。完整质量估值见 [质量预算](mass_budget.json)。
