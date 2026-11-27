# B1 机械臂 Unity 联调

## 旧资料与实时性

旧项目的 `Assets/Scripts/ROS_data.cs` 第 247–263、317–335 行订阅 `/JXB_data`，把 `Float64MultiArray.data[0..2]` 读作 `arm1..3`、`data[3]` 读作状态。第 339–356、360–364 行表明机械臂和小车两个回调共用同一份 CSV，时间戳是 Unity 本地记录时间。连接列来自定期检查 Connector 的 `HasConnectionError`。`Assets/Scripts/JXB_angles_input.cs` 第 58–60、84–91、133–139 行把弧度映射为 `[-arm1 × 180/π − 90, arm2 × 180/π − 90, −arm3 × 180/π]`，前三个关节绕 Y、Z、Z 轴。随资料保存的 `Assets/shenghao_getcar.unity` 第 8775、22921 行分别禁用了收数和跟随组件。

历史 `ROS_Data_20250907_113018.csv` 有 5,583 行，完整跨度 3.196 秒。`ROS_Connected=True` 的 3,576 行跨度 2.227 秒，含 490 个不同毫秒时间戳和 40 组三轴角度。已连接时段三轴峰峰变化分别约 0.00206°、0.00206°、0.00275°。日志留下了 Unity 处理过关节字段的证据。资料缺少实机编码器来源、发送端时间戳和 Unity 关节变换或录像，无法据此验收实机实时跟随、刷新率或端到端延迟。

旧项目使用 Unity ROS-TCP-Connector 和 ROS-TCP-Endpoint。当前只读跟随复用了旧包锁定的 Connector 提交 `c27f00c6cf750d2d0564349b3039d19aa3925e7c`。本机命令联调沿用 B1 的 rosbridge WebSocket。[Unity ROS-TCP-Connector](https://github.com/Unity-Technologies/ROS-TCP-Connector/tree/c27f00c6cf750d2d0564349b3039d19aa3925e7c) · [Unity ROS-TCP-Endpoint](https://github.com/Unity-Technologies/ROS-TCP-Endpoint)

## 虚拟机械臂跟随

1. 在 Unity Editor 打开 `Assets/Underwater/Scenes/UnderwaterResearchEditable.unity`，进入 Play 模式。通过 **Tools → Underwater → B1 Arm Feedback** 打开窗口。默认使用当前激活的水池机械臂，也可以选择另一个已有的 `PicoArmPoseDriver`。
2. 点 **演示 4 秒** 可直接观察三个关节在场景里转动。点 **选择历史 CSV** 按记录时间回放有 `ROS_Connected=True` 标记的关节角。历史实测来源待确认，幅度也很小，观察方向请使用演示。
3. 到现场后，填 ROS-TCP-Endpoint 的主机和端口，点击 **连接并只读跟随**。窗口只注册 `/JXB_data` 订阅。该接口使用 `std_msgs/Float64MultiArray`，前三项为弧度，第 4 项为标志。回调接受合法零位，拒绝长度不足或非有限值。收到的最新有效值会驱动虚拟关节，超过 0.5 秒没有有效数据时保持姿态。

跟随以第一条有效样本和当前虚拟姿态对齐，使用旧角度映射的相对变化及当前场景绑定轴。第 4 轴保持原位。绝对安装零位、正向和实机编码器映射留待现场确认。跟随期间暂停所选虚拟机械臂的 PICO 输入，停止后把控制交还给它。场景文件无需保存任何更改。

`Logs/B1/feedback_*.csv` 记录数据源、原始弧度、Unity 接收及写入变换的 UTC 时间和三个关节的变换读回角度。历史回放记录 CSV 相对时间，演示记录合成时间。在线日志可用于复核 Unity 端收到数据之后的应用时间。

## 本机单关节命令联调

Unity Editor 中选择 **Tools → Underwater → B1 Single Joint Dry Run**。Play 模式连接模拟接收器后，拖动滑块会转动所选场景机械臂的关节 1，并发送关节变换读回的相对角度。退出 Play 模式或暂停会断开场景联调。编辑模式提供线段关节预览。松手或窗口失焦发送保持，接收端模拟停臂。

本机测试采用标准的 rosbridge `advertise` 和 `publish`，由 `std_msgs/String` 携带测试数据，使用隔离话题 `/b1/dry_run/single_joint`。发送端和接收端分别记录时间。接收端在 200 ms 内无有效命令或连接关闭时进入模拟保持。模拟速度为 **1°/s**，命令偏移限为 **±3°**。超时后，同一连接补发的运动消息会被拒绝。[RobotWebTools rosbridge 协议](https://github.com/RobotWebTools/rosbridge_suite/blob/ros2/ROSBRIDGE_PROTOCOL.md)

运行自动联调需要 Unity 2022.3.15f1c1 和安装了 `websockets==15.0.1` 的 Python。可以把依赖安装到项目 `Logs/B1/runtime`。从项目根目录运行以下 PowerShell 命令，按本机安装路径选择两个可执行文件。

```powershell
& 'D:\软件\Miniconda3\python.exe' -m pip install --target 'Logs/B1/runtime' websockets==15.0.1
& '.\Tools\B1\Test-DryRun.ps1' -UnityEditor 'D:\软件\Unity-2022.3.15f1c1\Editor\Unity.exe' -Python 'D:\软件\Miniconda3\python.exe'
```

手动打开窗口前，可以在一个 PowerShell 窗口启动接收器。

```powershell
$env:PYTHONPATH = (Resolve-Path -LiteralPath 'Logs/B1/runtime').Path
& 'D:\软件\Miniconda3\python.exe' -B '.\Tools\B1\loopback.py' serve
```

使用 Unity 2022.3.15f1c1 自带的编译器编译了窗口、发送端和官方 Connector 代码。用 Connector 解码了合成 `Float64MultiArray`，验证了三轴映射、合法零位、无效数据和原 CSV 的回放解析。Unity 批处理被 `No valid Unity Editor license found` 阻断，场景画面与实时接收尚待在可启动的 Editor 内验证。独立 C# 发送端的网络测试已通过松手、静默超时和断连保持，超时后补发的运动消息也被拒绝。

```powershell
& '.\Tools\B1\Test-DryRun.ps1' -TransportOnly -Python 'D:\软件\Miniconda3\python.exe'
```

## 日志与时间

日志集中在 `Logs/B1`。Unity 发送端 `unity.jsonl` 和接收端 `receiver.jsonl` 以 `session` 和 `seq` 配对。独立 C# 测试使用 `transport_fixture.jsonl`，报告在 `report.json` 标出来源。Unity 的启动日志在 `unity_batch.log`。

| 字段 | 含义 |
| --- | --- |
| `unity_value_deg` | Unity 虚拟关节相对本次会话起始姿态的读回角度 |
| `fixture_input_deg` | 独立 C# 测试向发送端注入的角度。同一记录的 Unity 值为空 |
| `command_value_deg` | 要发送的关节相对偏移。保持事件的记录为空 |
| `measured_value_deg` | 实机编码器角度。离线记录为空 |
| `mock_encoder_deg` | 模拟接收器的绝对角度 |
| `command_unix_us` | Unity 组装命令的 UTC 微秒时间 |
| `received_unix_us` | 接收器取到消息的 UTC 微秒时间 |
| `mock_confirmed_unix_us` | 本机接收器接受偏移或执行模拟保持的时间 |

`received_unix_us − command_unix_us` 是同一台电脑的单程环回测量。实机需要记录机械臂侧的接收时间、SDK 确认时间和编码器读数。跨电脑需测量时钟偏差与不确定度，按照现有驱动可提供的消息标识配对。机械臂侧保留本地日志即可，Unity 侧保持单向发送。

## 实机接入与验收

先验证只读跟随。确认 `/JXB_data` 的发布节点确实读取实机编码器，在 Unity 和 ROS 主机同步时钟，保存发送时间与关节角，并用短视频记录实机和 Unity 的同一次单关节运动。这样可以把发布时间与 Unity 写入变换的时间配对。

实机命令路径待机械臂型号、控制器型号和厂家驱动资料确定。ROS 主机要运行 rosbridge，并由机械臂驱动使用厂商的控制接口执行目标。驱动适配要明确现有控制话题、消息类型、允许动作的那个物理关节及角度零位。首次实机运动前，由现场人员清空工作空间，把控制器速度设到最低档，并检查独立的硬件或 SDK 急停。

停在原地依赖机械臂侧的停机保持能力。必须核实控制器的通信丢失行为，特别是拟拔的网线同时承载 SDK 到控制器的通信时。接收端应在命令超时时取消未完成目标并请求 SDK 停止保持。控制器侧的保持与失联超时需要按实际驱动验证，重连后的运动由现场重新使能。

实机验收包括一段 30 秒内同时看见 Unity 和实臂的拖动及松手纪录、可配对的发送与机械臂确认时间、指定链路断开后的停臂与编码器记录。可先使用本机联调记录核对三类值的字段。
