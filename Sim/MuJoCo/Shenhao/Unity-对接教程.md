# Unity 对接 Shenhao 机械臂

## 简化版使用流程

如果 Unity 面板的「已收 … 帧」正在增加，说明机械臂反馈已接通，直接从第 3 步继续。

1. **启动沙箱。** 在 `vr-glove-hand` 根目录的 PowerShell 运行下面这行。看到 `Shenhao sandbox ready` 后，保持终端和 MuJoCo 窗口运行。

   ```powershell
   & 'D:\软件\Miniconda3\python.exe' -B '.\Sim\MuJoCo\Shenhao\sandbox.py'
   ```

2. **打开 Unity 演示。** 点击 **Tools → Shenhao → Open Sandbox Demo**，再点 **Play**，切到 **Game**。等「已收 … 帧」开始增长，再进行下一步。
3. **先手动试一遍。** 在 Game 面板点 **使能控制**，选择 **关节速度**，短按 `A` 或 `D` 后松开，确认 J1 角度变化。再分别点 **闭合** 和 **打开**，等 J5 反馈随动作变化。看到「窗口失焦，控制已停用」时，回到 Game 面板再点一次 **使能控制**。
4. **接入手套。** 在 HandDriver 开始向 `127.0.0.1:5555` 推流。回到 Game 面板，如显示 **接入手套接收器** 就点一下。张开手点 **记录张手**，握拳点 **记录握拳**。标定完成后确认控制已使能，再点 **开启跟手**。试一次握拳闭合、张手打开。不用手套时可跳过这一步。
5. **测一次时延。** 关闭 **跟手**，松开按键并等 J1 停稳。点 **测 J1 +** 或 **测 J1 −**。样本数增加后，可点 **导出 CSV**。
6. **结束。** 先点 **停止并停用**，再退出 Unity 的 Play 模式，最后回到沙箱终端按 `Ctrl+C`。

Unity 通过原项目的 UDP 协议控制机械臂。Unity 发送关节或末端运动指令，机械臂回传 `Joint1` 至 `Joint5` 的角度和电机电流，Unity 用反馈更新模型和夹爪控制。演示场景默认连接本机 MuJoCo 沙箱，触觉字段已保留，触觉功能关闭。

## 1. 本机启动沙箱和 Unity

1. 从 `vr-glove-hand` 根目录，在 PowerShell 直接启动已有的 Miniconda Python。终端显示 `Shenhao sandbox ready` 后，保持 MuJoCo 和终端运行。

   ```powershell
   & 'D:\软件\Miniconda3\python.exe' -B '.\Sim\MuJoCo\Shenhao\sandbox.py'
   ```

   这条命令只启动 MuJoCo，UDP `14551` 反馈端口留给 Unity。仅需要 Unity 画面时，在命令末尾加 `--headless`。原 Catkin 工作空间移到其他路径时，传入 `--source '工作空间路径'`。Python 装在其他目录时，替换第一段路径。沙箱的模型、可选启动脚本和独立测试见 [沙箱说明](./README.md)。

2. 使用 Unity 2022.3.15f1c1 打开 `vr-glove-hand`。在菜单点 **Tools > Shenhao > Open Sandbox Demo**，也可在 Project 视图中打开 `Assets/Shenhao/Scenes/ShenhaoSandbox.unity`。按 **Play**，打开 **Game** 视图。
3. 演示面板默认监听 `14551`，目标为 `127.0.0.1:14550`。确认显示「已收到机械臂反馈，待使能」，且「已收 … 帧」持续增长。若没有反馈，点 **开始监听** 或 **零指令探测**。探测会发送一帧全零指令，供 `auto` 模式记录 Unity 的来源 IP。该指令会停止同一目标上的现有运动，使用前先确认 Unity 是唯一操作者。
4. 点 **使能控制**。先短按 `A` 或 `D`。Unity 的 J1 数字、画面与 MuJoCo 应一起变化。面板显示的是收到的角度（°）和电流（mA）。用 **停止并停用**、`Esc` 或空格结束控制。

键盘需要 Game 视图有焦点。若工程切换成仅使用新 Input System，进入 **Edit > Project Settings > Player > Other Settings > Active Input Handling**，选择 **Both** 或 **Input Manager (Old)**，再按 Unity 提示重启编辑器。

## 2. 运动控制和夹爪

| 按键（负 / 正） | 关节速度模式 | 末端速度模式 |
| --- | --- | --- |
| `A` / `D` | J1，底座 | 上位机坐标 Y |
| `S` / `W` | J2，肩部 | 上位机坐标 X |
| `Q` / `E` | J3，肘部 | 上位机坐标 Z |
| `Z` / `X` | J4，腕部 | 腕部输入 |

- 长按点动，松开撤销该轴指令。末端模式使用原规划器的上位机坐标，Unity 场景里的 X/Y/Z 轴仅用于显示。零位附近手臂接近全伸直，可先在末端模式短按 `S` 向负 X 缩回，再尝试横移。
- 未开启跟手时，可以点 **打开** 和 **闭合** 测试 J5。控制器根据「目标角 − 收到的 J5 角度」逐次修正，进入默认 `2°` 容差后停止该路输入。默认打开/闭合目标为 `0°` / `400°`，这是沙箱设定的电机轴角度。接入实机后用现场校核的夹爪角度作为目标。
- 默认超过 `0.30 s` 未读到新机械臂反馈、窗口失焦、暂停或退出场景时，Unity 会停用控制。需要时会尝试发送全零停止帧。UDP 零指令属于软件停用，网络断开时不能保证到达电机。

## 3. 接入手套并标定

1. 打开现有 UdexReal `HandDriver.exe`。本机可在工作区的 `Offline/HandDriver/HandDriver.exe` 找到它。连接手套并完成 HandDriver 自身的校准。在 **Unity** 或 **UDP/Motive Stream** 输出中填 Unity 所在机器的 IP、UDP `5555`，开始推流。同一台电脑使用 `127.0.0.1`。也可参照 [HandDriver 原工程说明](../../../HANDDRIVER_UNITY_SETUP.md)。
2. 回到 Unity Game 面板，在「夹爪与手套」点 **接入手套接收器 · UDP 5555**。演示场景会寻找现有 `Network`，找不到时使用现有 HandDriver 接收组件创建一个。每个端口保留一个接收器。若要指定手套，在 Inspector 的 `ShenhaoGloveInput` 设置 `Left Hand`，并可填写 HandDriver 的精确 `Role`。`Role` 留空时固定到首个读到的完整角色。
3. 保持手掌完全张开，点 **记录张手**。再完整握拳并保持，点 **记录握拳**。顺序是先张手、后握拳。组件读取食指至小指的近端弯曲数据，至少需要三根手指在两姿态之间有 `12°` 或更多的差值。标定只保留在本次运行。更换左右手、角色或重新进入 Play 后重新标定。
4. 看到标定完成后，保持一只手在清晰的张开或握拳姿态。确保机械臂已使能，点 **开启跟手**。默认张手对应打开、握拳对应闭合。需要反向时，在 `ShenhaoArmController` 的 **Gripper feedback loop** 勾选 `Invert Glove Mapping`，即可让握拳打开、张手闭合。

两次标定把各指弯曲归一化到 `0–1`。默认分数达到 `0.65` 判定握拳，降到 `0.35` 判定张开。两阈值之间保持上一有效姿态，降低抖动。完整手套帧超过 `0.25 s` 未更新时不再给夹爪增加新指令。重新收到有效姿态后，控制器继续按 J5 实际反馈计算误差。

## 4. 在自己的 Unity 场景调用

给场景物体添加 `ShenhaoArmController`，按需添加 `ShenhaoGloveInput` 并指定 HandDriver `Network`。控制器 Inspector 中配置 `Arm IPv4`、`Command Port`、`Feedback Port` 和 `Feedback Bind IPv4`。自定义脚本和演示键盘应只保留一个轴输入来源。

```csharp
using Shenhao;
using UnityEngine;

public sealed class MyShenhaoJog : MonoBehaviour
{
    [SerializeField] private ShenhaoArmController arm;

    public void EnableMotion() => arm.ArmMotion();
    public void OpenGrip() => arm.RequestGripper(false);
    public void CloseGrip() => arm.RequestGripper(true);
    public void Stop() => arm.StopMotion();

    public void SetJogInput(Vector3 jointSpeedDegPerSec, float wristDegPerSec)
    {
        arm.RequestJointVelocity(jointSpeedDegPerSec, wristDegPerSec);
    }

    public void ReleaseJogInput() => arm.ReleaseArmMotion();
}
```

`SetJogInput` 可以接到自己的 VR 输入或 UI，在有效操纵期间每帧调用，松开调用 `ReleaseJogInput()`。默认超过 `0.16 s` 未刷新轴请求会撤销运动输入。其它常用入口如下。

| 接口 | 用法 |
| --- | --- |
| `Connect()` / `Disconnect()` | 开始监听或关闭连接。需要 `HasFreshFeedback` 后再调用 `ArmMotion()` |
| `RequestJointVelocity(Vector3, float)` | J1–J3 和 J4 的指令输入，单位 `°/s` |
| `RequestCartesianVelocity(Vector3, float)` | 原项目的 `vx, vy, vz`，单位 `m/s`。腕部输入为 `°`，由原规划器换算每帧动作 |
| `RequestGripperDegrees(float)` | 给 J5 电机目标角，控制器用最新反馈逐步逼近 |
| `FollowGlove(bool)` | 标定完成后开启或关闭跟手 |
| `Latest` / `FeedbackReceived` | 读取最新反馈或订阅每帧反馈。`Position.J1…J5` 单位 `°`，`Current.J1…J5` 单位 `mA` |

## 5. 测量指令到运动反馈的时延

1. 在沙箱中保持 Unity 使能，松开方向键，关闭 **跟手**，等待手动夹爪动作结束。等 J1 稳定后点 **测 J1 +** 或 **测 J1 −**。每次测量都会对 J1 施加一个小幅速度指令。
2. 默认探测输入为 `±3°/s`，连续发包阶段上限为 `0.24 s`，达到阈值可提前结束。测量要求最近反馈不超过 `0.12 s`，至少三帧跨越 `50 ms`，J1 在 `0.10°` 的稳定带内，并且至少已经 `0.25 s` 未发送运动。超时时间默认 `1.5 s`，结束后会发送零指令。阈值、指令大小、脉冲时长和超时可在 `ShenhaoArmController` 的 **J1 latency probe** 调整。
3. 时间起点是 Unity 成功发送首帧速度指令时的单调时钟，终点是 Unity 首次读到 J1 沿指定方向相对基线移动至少 `0.6°` 的反馈时刻。差值为动作响应时延，包含 UDP 传输、控制更新、机械臂响应、反馈发包周期和 Unity 读包调度。原协议不含设备时间戳、序列号或应答标识，无法从该值拆出纯网络 RTT 或单向传播时间。面板的「包间隔」和「距最近」是接收质量指标，可分别观察。
4. 两方向轮流多测几次，留出停稳时间。面板显示成功样本数、中位数 `P50` 和最近秩法 `P95`。超时、反向反馈越过阈值或被停止取消的试次不纳入统计。点 **导出 CSV**，路径会显示在面板。文件保存到 `Application.persistentDataPath/Shenhao/latency-*.csv`，含发送和接收单调时间（秒）、响应时延（毫秒）、基线及确认角度、方向和阈值。比较沙箱与真机时，使用相同探测条件并记录各自的反馈频率。

## 6. 从沙箱切换到真实机械臂

1. 在 Unity 先 **停止并停用**、**断开**。退出沙箱。请由现场操作人员核对机械臂零点、关节方向、夹爪行程、可运动区域和物理急停，先在空载条件下验证。真机一侧继续使用原项目的 ROS 1 电机驱动、规划器和 UDP 通信节点。
2. Linux 端在原 Catkin 工作空间中加载已经构建好的环境。按现场流程先启动 ROS master，再在各终端加载 `devel/setup.bash`。用以下入口启动对应节点，把示例 `192.168.1.30` 换成 Unity 的真实局域网地址。

   ```bash
   source devel/setup.bash
   roslaunch erob_master_ros1 erob_canopen.launch
   ```

   ```bash
   source devel/setup.bash
   rosrun planner planner
   ```

   ```bash
   source devel/setup.bash
   unity_ipv4=192.168.1.30
   roslaunch remote_communicator remote_communicator.launch \
     command_bind_host:=0.0.0.0 command_port:=14550 \
     feedback_mode:=fixed feedback_host:="$unity_ipv4" feedback_port:=14551 \
     feedback_arm:=5 feedback_joint_count:=5 tactile_enabled:=false
   ```

   也可用原桥接节点的 `auto` 模式，在停止其他上位机后由 Unity 发 **零指令探测**，让桥接节点记录 Unity 的地址。ROS 使用 `/od_mp_order` 的 `interfaces/MpOrder` 和 `/erob_joint_state_real` 的 `sensor_msgs/JointState`。规划器默认给驱动发 `/target_velocity` 和 `/target_position_order`。以实机现有部署为准核对 `simulator_as_target: False`、`use_angle_degree: True` 和 `output_mode: velocity`。
3. 在 Unity 停止 Play 后，将 `Arm IPv4` 改成运行 `remote_communicator` 的 Linux 主机 IP。默认反馈端口仍为 `14551`，`Feedback Bind IPv4` 保持 `0.0.0.0` 或指定 **Unity 本机** 的机器网卡 IPv4。让 Linux 主机可接收 UDP `14550`，Unity 机可接收来自这台 Linux 主机的 UDP `14551`。Unity 使用手动配置的 IP 和端口，并按配置过滤反馈来源。
4. 保持未使能，先核对五路反馈的顺序、方向和读数。现场允许后用低速、短脉冲逐轴点动，确认 Unity 回传与实机动作一致，再确认夹爪目标范围并开启跟手。实际速度变化还受 eRob 固件和原驱动的脉冲换算影响，应以实测为准。保留独立物理急停。沙箱结果可用于验收协议和 Unity 控制流程，实机行程、速度、停机行为和通信仍需现场联调。

默认 UDP 布局来自原项目。Unity 发往 `14550` 的运动包为 28 字节小端 `<ii5f`，含 `arm=5`、模式 `1` 或 `2` 和五个浮点输入。`14551` 回传 52 字节小端 `<i5f5fif`，五路角度和五路电流之后是预留抓取状态与夹持力。`14552` 是原项目的可选发现端口，Unity 当前使用手动地址，无需依赖发现包。

## 7. 常见问题

| 现象 | 排查 |
| --- | --- |
| PowerShell 显示 `PSSecurityException` 或「禁止运行脚本」 | 用第 1 节的 `python.exe` 命令启动沙箱。该命令不加载 `.ps1`，无需调整系统执行策略 |
| `14551` 绑定失败或连接失败 | 关掉沙箱自带的 Tk 控制面板，用第 1 节的命令重启。关闭另一份正在 Play 的 Unity、独立 UDP 测试端或已占该端口的进程 |
| 一直等待机械臂反馈 | 看沙箱是否打印 `ready`。检查 IPv4、端口、网卡和防火墙。远端用 `fixed` 时，将反馈目标填成 Unity 的 IP。用 `auto` 时确认独占控制并发全零探测 |
| 有反馈，键盘不动 | 点击 Game 视图并点 **使能控制**。检查是否失焦、反馈过期或启用了仅新 Input System。先试关节模式的 J1 |
| 手套读取不到或标定失败 | 核对输出目标为 Unity IP 的 UDP `5555`，复用一个 `Network` 接收器。确认角色名和左右手，先完全张开再完整握拳 |
| 夹爪方向相反 | 在 `ShenhaoArmController` 中切换 `Invert Glove Mapping`。若手动打开/闭合也反向，检查 `Open Degrees` 和 `Closed Degrees` 的目标设定 |
| 时延探测按钮无法启动或样本超时 | 关闭跟手，停止所有点动和夹爪动作，等待稳定反馈。核对 J1 有足够活动范围，查看面板包间隔和 J1 反馈变化 |

## 8. 自动检查 UDP 链路

在 `vr-glove-hand` 根目录运行下列命令。脚本使用 Unity 自带的 Mono 编译同一份 C# UDP 和时延代码，并启动一份独立的无窗口 MuJoCo 沙箱。检查会用本机测试端口发送运动、夹爪和停止指令，验证五路反馈、触觉字段与统计输出。它适合在打开 Unity 场景前检查接口和依赖。

```powershell
& '.\Tools\Shenhao\Test-ShenhaoSandbox.ps1'
```

工作空间路径不同时传入 `-Source '工作空间路径'`。运行日志保存在 `Logs/Shenhao/MonoSmoke`。
