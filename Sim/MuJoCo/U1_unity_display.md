# U1 WA100 MuJoCo → Unity

MuJoCo 使用 A1b 固定腕模型，每次 `mj_step` 推进 **0.001 s**。每 20 步向 `127.0.0.1:15001` 发送一帧实际 `qpos` 弧度值，名义发送频率为 50 Hz。Unity 取最新帧直接更新关节变换，等待新帧时保持当前姿态。数据包含运行编号、步号和 MuJoCo 仿真时间。[MuJoCo 模型选项](https://mujoco.readthedocs.io/en/3.3.7/XMLreference.html#option)

U1 接管所选的场景手时，暂停原手的层级，显示副本只保留网格和关节变换。副本根的 Rigidbody 为 `isKinematic=true`，关闭重力、碰撞和插值。`Thumb_J1_Pitch` 保留在层级中，U1 接管期间禁用它的映射和闭合度计数，显示枢轴保持 0°，映射表标记 `unmapped`。停止 U1 后恢复原手。场景和 mapper 资产无需保存变更。[Unity kinematic Rigidbody](https://docs.unity3d.com/2022.3/Documentation/ScriptReference/Rigidbody-isKinematic.html)

角度按 `unity_deg = sign × mjcf_rad × 57.29578` 换算。取负的两轴是 `Thumb_J1`（Unity `Thumb_J1_Yaw`）和 `Thumb_J3`。拇指屈曲 `Thumb_J2` 和四指八轴均取 +1。`full` 按 A1b 关键帧以 `mj_forward` 生成，三轴拇指从 `[75°, 50°, 50°]` 换算为 `[−75°, 50°, −50°]`。中指、无名指、小指各两轴受 1.57 rad 限位，实际为 89.954374°。[关节映射](u1_joint_map.json)

## 查看运行和关节角

1. 在 Unity 打开 `Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity`，进入 Play 模式，从 **Tools → Underwater → U1 WA100 MuJoCo Display** 打开窗口。选择要显示的 WA100，点 **开始接收**。
2. 在项目根目录启动发送端。下面命令使用本机隔离的 MuJoCo 3.3.7 环境，其他电脑可使用装有 `mujoco==3.3.7`、NumPy 和 Pillow 的 Python。停止发送用 `Ctrl+C`。

   ```powershell
   $env:PYTHONPATH = (Resolve-Path -LiteralPath 'Logs/MuJoCo/u1-runtime').Path
   & 'D:/软件/Miniconda3/python.exe' -B Sim/MuJoCo/u1_stream.py
   ```

3. 点 **打印当前 11 轴**，在 Console 查看 MuJoCo 弧度和角度、Unity 换算目标、Unity 关节变换读回值和逐轴误差。要复看固定 `full`，先执行下方验证命令，再点 **加载 full 自检**。验收取同一坐标约定下目标与读回值的最大绝对差，要求 **<0.1°**。

## 验证证据

从项目根目录运行命令。省略 `-UnityEditor` 只跑 MuJoCo、C# 和 UDP 环回。指定编辑器时，工具再打开 A1b 场景读取水池、海底两套手的实际 Transform。

```powershell
& '.\Tools\Test-Wa100U1.ps1' -Python 'D:/软件/Miniconda3/python.exe' `
    -UnityEditor 'D:/软件/Unity-2022.3.15f1c1/Editor/Unity.exe'
```

`Logs/MuJoCo/U1` 集中保存验证证据。`clock_report.json` 记录 5000 步、5.000 s、0 warning。`managed_report.json` 逐轴记录以两套场景手的保存锚点运行显示端 C# 四元数代码的结果。全握最大差约 0.000024°，UDP 环回收到第 1000 步。A1b `unity_pose_alignment` 回归通过。

此前 Unity 批处理报告 `No valid Unity Editor license found`。图形编辑器已通过下方 Play 验收。批处理可用时会生成 `unity_full_report.json`，窗口的手动全握读数保存在 `unity_full_single.json`。

## 图形编辑器的 Play 验收

先运行 `python Sim/MuJoCo/u1_play_review.py prepare`。在图形 Editor 选择 **Tools → Underwater → U1 Review Four Poses in Play**。工具使用 A1b 正式场景，在 Play 中给两套手应用四个 MuJoCo 关键帧，按与 MuJoCo 一致的观察方向截图。它在 `full` 停止写关节角 30 秒，记录指节相对掌座的漂移以及指节在世界坐标中的位移。

运行结束后执行 `python Sim/MuJoCo/u1_play_review.py assemble`。`Logs/MuJoCo/U1/Play` 内的 `compare_*.png` 按 MuJoCo、水池 Unity、海底 Unity 排列。`pitch_zero_comparison.png` 显示两套手在 `open` 和 `full` 时的拇指根，`report.json` 保存原生读数、逐姿态拇指朝向误差和静置结果。

本机图形 Editor 在两套手通过四姿态验收。11 轴最大读回误差约 0.000019°，拇指相对掌座的最大朝向差约 0.000033°。两套手同时静置 30.03 秒，各取得 1,978 帧，位移和转角读数均为 0。`Thumb_J1_Pitch` 四个姿态均为 0°，展开时的轴座外露和掌壳开口记录在 `Logs/MuJoCo/U1/Play/visual_review.md`。
