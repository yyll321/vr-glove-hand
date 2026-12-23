# Shenhao 机械臂沙箱

使用 MuJoCo 模拟原 ROS 1 工作空间的四轴机械臂和第五路电动夹爪。Windows 可以直接调试原上位机 UDP 协议，ROS 1 环境也可以使用原版 `planner` 驱动模拟关节。默认监听本机回环地址，触觉关闭。

使用 Unity 控制、接入 UdexReal 手套、测量运动反馈时延或切换实机，请见 [Unity 对接教程](Unity-对接教程.md)。

手柄局部坐标、J1–J5 绝对目标、ROS1 话题和外力退让试验见 [Unity 与 ROS-TCP 手柄遥操作](Unity与ROS-TCP手柄遥操作.md)。新链路的沙箱选择 `--transport ros-vr`，使用独立的 `/shenhao_sim` 话题。

## 启动

从 `vr-glove-hand` 根目录运行以下 PowerShell 命令。当前电脑可直接使用已有的 Miniconda、MuJoCo 和原项目文件。

```powershell
& .\Sim\MuJoCo\Shenhao\Start-Sandbox.ps1
```

启动后会打开 MuJoCo 和控制台面板。控制台选「关节」或「末端」，设定输入后按住发送，松开会发送一次全零空闲指令。MuJoCo 窗口按 `R` 可复位。机械臂在全伸直零位附近时，末端可先用小幅负 `X` 指令缩回，再尝试横向移动。

PowerShell 提示禁止运行 `.ps1` 时，可在同一目录直接启动 MuJoCo。接入 Unity 时也可使用这条命令，它把反馈端口留给 Unity。

```powershell
& 'D:\软件\Miniconda3\python.exe' -B '.\Sim\MuJoCo\Shenhao\sandbox.py'
```

原项目另存时加 `-Source '完整路径'`。脚本接受 Catkin 根目录，也接受其外层同名目录。其他电脑可用 Python 3.11 或更高版本安装 `requirements.txt`，再通过 `-Python` 指定解释器。`-Headless` 可关闭查看器和面板，`-NoPanel` 仅关闭面板，适合接入上位机。窗口显示的角度是仿真反馈当前值，电流读数来自模型估算。

## UDP 接口

| 方向 | 默认端口 | 字节布局 |
| --- | --- | --- |
| 上位机 → 沙箱 | `14550` | 小端 `<ii`，依次为 `arm=5`、模式，再跟相应数量的 `float32` |
| 沙箱 → 上位机 | `14551` | 小端 `<i5f5fif`，52 字节。`arm=5`、`Joint1..5` 角度（°）、`Joint1..5` 电流（mA）、抓取类别、夹持力。约 30 Hz |
| 发现信标 | `14552` | 小端 `<4sBBiHH20s`，34 字节。`RCD1`、版本 `1`、类型 `1`、`arm=5`、命令端口、反馈端口、固定长名称。约 1 Hz |

- 模式 `1` 采用五个关节速度（°/s）。实际控制结构为 `Joint1..3` 速度、`Joint4..5` 位置，夹爪位置以当前反馈为基准更新。
- 模式 `2` 采用 `[vx, vy, vz, wrist, gripper]`。前三个是上位机坐标系的末端速度（m/s）。当前 C++ 把腕部输入（°）按最近圈数展开后用于计算每帧增量，夹爪输入（°）直接叠加到反馈角度。
- 模式 `4` 可解析四个浮点值，当前规划器对非零指令保持已有目标。模式 `3` 不适用于 `arm=5`。全零指令进入空闲。结构正确但有非有限值的包会被过滤，防止仿真状态失效。
- `auto` 将反馈发往最近有效指令的来源 IP 和设定的反馈端口，来源超过 3 秒后回退到广播地址。本机启动时回退目标为 `127.0.0.1`。切换到局域网时用 `sandbox.py --bind 0.0.0.0`，也可选择 `--feedback-mode fixed --feedback-host <上位机IP>`。
- 抓取类别和夹持力的字段及大小保留为 `int32` 和 `float32`，禁用触觉时分别为 `0` 和 `0.0`。`tactile.py` 提供后续接入位置。

## ROS 1 联调

在隔离的 ROS 1 master 下，以已安装 `rospy`、`sensor_msgs`、`std_msgs` 和 MuJoCo 的同一个 Python 环境运行。

```bash
python -B sandbox.py --source /path/to/shenhao_new_ws --transport ros --headless
```

虚拟驱动订阅 `/target_velocity` 和 `/target_position_order` 的 `sensor_msgs/JointState`，支持按 `name` 稀疏更新。它按 100 Hz 发布 `/erob_joint_state_real` 和 `/erob_status`。关节顺序为 `Joint1..Joint5`，`position` 为度，`velocity` 为度/秒，`effort` 按原驱动的 mA 数值承载电流。启动原 `planner` 和 `remote_communicator` 即可保留原 ROS 规划及通信逻辑。ROS 适配器覆盖默认速度和位置控制话题。CANopen 帧、力矩和电流指令、维护服务以及真机故障状态均在本版范围外。Windows 侧的验收覆盖独立 UDP 链路，ROS 1 实际运行仍需在具备该环境的机器上联调。

## 模型和验证

原 `arm5_urdf` 的关节原点、轴向、惯量和网格均在运行时读取。源 URDF 的关节限位为零占位，前四轴按连续关节处理。夹爪目标按现有驱动的 `0–400°` 限位。速度和加速度采用 eRob 源码的脉冲换算，数值经过 `/60` 和编码器每圈 `360°` 的转换。实机伺服调校和固件限速尚未标定。两片原始指爪网格由腕部 CAD 分离，手指铰链位置、传动比例和电机动力学基于可见几何及现有驱动参数近似，电流由仿真力矩折算。默认初始关节为零，复位也回到零位。

Windows 本机可运行 `python -B -m unittest discover -s Sim/MuJoCo/Shenhao -v`。检查包含原 URDF 运动学、默认规划逻辑、UDP 帧格式和发现、本机指令驱动仿真、反馈数值和停止行为。UDP 环回与动力学仿真需要可用的本机套接字。
