# Unity 对接 Shenhao 机械臂

在 `UnderwaterRadarSurveyEditable` 联调显控网页、PICO 位姿和夹爪时，见[显控与水下场景对接](显控与水下场景对接.md)。

## 简化版使用流程

如果 Unity 面板显示 **反馈已连接**，可直接从第 3 步继续。

1. **启动沙箱。** 在 `vr-glove-hand` 根目录的 PowerShell 运行下面这行。看到 `Shenhao sandbox ready` 后，保持终端和 MuJoCo 窗口运行。

   ```powershell
   & 'D:\软件\Miniconda3\python.exe' -B '.\Sim\MuJoCo\Shenhao\sandbox.py'
   ```

2. **打开 Unity 演示。** 更新代码后，先退出旧 Play，等 Unity 编译完成。点击 **Tools → Shenhao → Open Sandbox Demo**，再点 **Play**，切到 **Game**，等面板显示 **反馈已连接**。
3. **先验证机械臂和夹爪。** 在 Game 内点 **使能控制 → 点动 J1 +**，看 J1 角度变化。也可在 **关节速度** 模式按住 `A` 或 `D` 半秒。夹爪先点 **闭合**，等 J5 实测上升并到位，再点 **打开**，确认它回落。切到其他窗口后若已停用，回 Game 再使能。
4. **试 PICO 手柄，可跳过。** 用现有 PICO Live Preview 接好头显和两只手柄。回 Game 使能，等 **双手柄就绪**。两杆回中并松开握持键，再按住右手握持键。依次拨左杆横向、左杆纵向、右杆横向、右杆纵向，确认 J1、J2、J3、J4 分别变化。松开握持键，确认手柄点动结束。
5. **试手套，可跳过。** 若 WA100 采集仍占用 `5555`，在 Unity 点 **改用 UDP 15555**，HandDriver 输出也设为 `127.0.0.1:15555`。戴手套的同一只手若握着手柄，先松开握持键再验证开合。Unity 收到完整帧后，依次 **记录张手 → 记录握拳 → 开启跟手**。确认握拳使 J5 上升、张手使 J5 回落。
6. **测时延，可跳过。** 关闭跟手、松开握持键，等夹爪和 J1 停稳。保持使能，点 **测 J1 +** 或 **测 J1 −**。样本数增加后可 **导出 CSV**。
7. **结束。** 先点 **停止并停用**，再退出 Unity 的 Play 模式，最后回沙箱终端按 `Ctrl+C`。

Unity 通过原项目的 UDP 协议控制机械臂。Unity 发送关节或末端运动指令，机械臂回传 `Joint1` 至 `Joint5` 的角度和电机电流，Unity 用反馈更新模型和夹爪控制。演示场景默认连接本机 MuJoCo 沙箱，触觉字段已保留，触觉功能关闭。

## 1. 本机启动沙箱和 Unity

1. 从 `vr-glove-hand` 根目录，在 PowerShell 直接启动已有的 Miniconda Python。终端显示 `Shenhao sandbox ready` 后，保持 MuJoCo 和终端运行。

   ```powershell
   & 'D:\软件\Miniconda3\python.exe' -B '.\Sim\MuJoCo\Shenhao\sandbox.py'
   ```

   这条命令只启动 MuJoCo，UDP `14551` 反馈端口留给 Unity。仅需要 Unity 画面时，在命令末尾加 `--headless`。原 Catkin 工作空间移到其他路径时，传入 `--source '工作空间路径'`。Python 装在其他目录时，替换第一段路径。沙箱的模型、可选启动脚本和独立测试见 [沙箱说明](./README.md)。

2. 使用 Unity 2022.3.15f1c1 打开 `vr-glove-hand`。在菜单点 **Tools > Shenhao > Open Sandbox Demo**，也可在 Project 视图中打开 `Assets/Shenhao/Scenes/ShenhaoSandbox.unity`。按 **Play**，打开 **Game** 视图。
3. 演示面板默认监听 `14551`，目标为 `127.0.0.1:14550`。等 **反馈已连接**。若面板显示未连接，点 **连接**。已经连接但一直等待反馈时，可点 **零指令探测**，供 `auto` 模式记录 Unity 的来源 IP。探测会发一帧全零指令并停止同一目标上的现有运动，使用前先确认 Unity 是唯一操作者。
4. 点 **使能控制**，再点 **点动 J1 +**，确认 J1 角度变化。需要查看收发包时，再展开 **查看链路诊断**。在 **关节速度** 模式按住 `A` 或 `D` 约半秒后松开。用 **停止并停用**、`Esc` 或空格结束控制。

键盘需要 Game 视图有焦点。新旧 Unity 输入系统均可使用。切换窗口会停用控制，回到 Game 后再点 **使能控制**。

## 2. 运动控制和夹爪

| 按键（负 / 正） | 关节速度模式 | 末端速度模式 |
| --- | --- | --- |
| `A` / `D` | J1，底座 | 上位机坐标 Y |
| `S` / `W` | J2，肩部 | 上位机坐标 X |
| `Q` / `E` | J3，肘部 | 上位机坐标 Z |
| `Z` / `X` | J4，腕部 | 腕部输入 |

- 键盘短按和鼠标 **点动 J1 ±** 各发一个约 `0.20 s` 的短脉冲。按住键盘可连续点动，松开后停止。J1–J5 数值来自机械臂反馈，面板固定列宽，每秒刷新约 4 次。收发包计数在 **查看链路诊断** 内，每秒更新一次。控制仍使用原始反馈。末端模式使用原规划器的上位机坐标。零位附近接近全伸直，可先在末端模式按 `S` 向负 X 缩回，再尝试横移。
- 未开启跟手时，先点 **闭合**，看「J5 实测 → 目标」与剩余角度，等到位后再点 **打开**。控制器根据收到的 J5 角度逐步逼近目标，进入默认 `2°` 容差后停止。沙箱默认目标为 `0°` / `400°`，启用本机沙箱配置时完整行程仍需数秒。连接真实机械臂时使用经现场核对的目标角度。如果通过回环隧道连实机，关闭 `Use Sandbox Grip Profile`。
- 默认超过 `0.30 s` 未读到新机械臂反馈、窗口失焦、暂停或退出场景时，Unity 会停用控制。需要时会尝试发送全零停止帧。UDP 零指令属于软件停用，网络断开时不能保证到达电机。

### 2.1 PICO 手柄点动 J1–J4

先在当前 Windows 工程用现有 PICO Live Preview 连接头显和左右手柄。Unity 在 PC 端运行时，沙箱地址和手套推流仍可使用本机 `127.0.0.1`。保持 Game 有焦点，确认面板显示双手柄在线，再使能并用下面的映射逐轴验证。

| 手柄输入 | 关节 |
| --- | --- |
| 左摇杆左右 | J1 底座 |
| 左摇杆前后 | J2 肩部 |
| 右摇杆左右 | J3 肘部 |
| 右摇杆前后 | J4 腕部 |

两杆回中后才开始按右手**侧面的握持键**。接管期间手柄始终发送关节速度，摇杆有死区且键鼠让出四轴。松开握持键、手柄断开或跟踪丢失均撤销手柄点动。J5 仍由手套或面板控制。如果 Game 提示「等待双手柄有效输入」，先确认 PICO 串流已连接、两只手柄均已唤醒，且手柄能被 Unity XR 识别。

## 3. 接入手套并标定

1. 在 Unity **Game** 面板选 **接收 UDP 5555** 或 **改用 UDP 15555**。如果 WA100 手套采集等程序已占用 `5555`，选 `15555`。面板会区分端口占用、已监听但未收包、已收包但缺少完整手套帧，以及有效帧。
2. 打开现有 UdexReal `HandDriver.exe`。本机可在工作区的 `Offline/HandDriver/HandDriver.exe` 找到它。完成 HandDriver 自身的校准，在 **Unity** 或 **UDP/Motive Stream** 输出中填 Unity 所在机器的 IP 和上一步选的同一 UDP 端口后开始推流。本机使用 `127.0.0.1`。面板收到有效帧后，标定按钮才会启用。若指定手套，可在 `ShenhaoGloveInput` 填精确的 `Role` 并设置 `Left Hand`。`Role` 留空时固定到首个读到的完整角色。 [HandDriver 原工程说明](../../../HANDDRIVER_UNITY_SETUP.md)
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
| 手套端口占用或出现 `SocketException 10048` | 若 `5555` 被 WA100 采集程序占用，Unity 点 **改用 UDP 15555**，HandDriver 输出也改到 `15555`。需要保持其他工具仍在 `5555` 收包时，使用支持多目标的推流配置 |
| 手套显示监听中但标定按钮为灰色 | 按面板状态核对 HandDriver 已推流、目标 IP 和端口一致。收到数据但帧不完整时，检查 `Role` 与左右手设置，再按张开、握拳顺序标定 |
| 夹爪方向相反 | 在 `ShenhaoArmController` 中切换 `Invert Glove Mapping`。若手动打开/闭合也反向，检查 `Open Degrees` 和 `Closed Degrees` 的目标设定 |
| 时延探测按钮无法启动或样本超时 | 关闭跟手，停止所有点动和夹爪动作，等待稳定反馈。核对 J1 有足够活动范围，查看面板包间隔和 J1 反馈变化 |

## 8. 自动检查 UDP 链路

在 `vr-glove-hand` 根目录运行下列命令。脚本使用 Unity 自带的 Mono 编译同一份 C# UDP 和时延代码，并启动一份独立的无窗口 MuJoCo 沙箱。检查会用本机测试端口发送运动、夹爪和停止指令，验证五路反馈、触觉字段与统计输出。它适合在打开 Unity 场景前检查接口和依赖。

```powershell
& '.\Tools\Shenhao\Test-ShenhaoSandbox.ps1'
```

工作空间路径不同时传入 `-Source '工作空间路径'`。运行日志保存在 `Logs/Shenhao/MonoSmoke`。

## 9. 联调通过后导出 Unity 端

先在沙箱验收 PICO 四轴、松开握持键后停止、手套 J5 开合和反馈更新。验收成功后退出 Play，点 **Tools → Shenhao → Portable → Validate Package Contents**，再点 **Export Unity Package...**。默认目录为 `Logs/Shenhao/Package/`。另一台电脑导入 `.unitypackage` 后，点 **Tools → Shenhao → Portable → Open or Create Demo** 就可生成干净示例。PICO 软件、HandDriver、Python 沙箱和原 CAD 需从各自来源准备。安装和配网步骤见 [Unity 端安装说明](../../../Assets/Shenhao/PORTABLE.md)。
