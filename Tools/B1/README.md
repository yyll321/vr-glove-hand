# B1 单关节 rosbridge 联调

## 本机联调

Unity Editor 中选择 **Tools → Underwater → B1 Single Joint Dry Run**。窗口在连接后通过 `ws://127.0.0.1:19090/` 发单向消息。拖动滑块转动窗口的虚拟关节，松手发送保持，窗口失焦也结束拖动。接收端模拟单关节运动和停臂。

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

本机这次使用 Unity 2022.3.15f1c1 自带的编译器编译了窗口与发送端。Unity 批处理报告 `No valid Unity Editor license found`，因此使用同一份 C# 发送端独立运行以下网络测试。已验证松手、静默超时和主动关闭 WebSocket 均触发模拟保持，也验证了超时后补发的运动消息被拒绝。

```powershell
& '.\Tools\B1\Test-DryRun.ps1' -TransportOnly -Python 'D:\软件\Miniconda3\python.exe'
```

## 日志与时间

日志集中在 `Logs/B1`。Unity 发送端 `unity.jsonl` 和接收端 `receiver.jsonl` 以 `session` 和 `seq` 配对。独立 C# 测试使用 `transport_fixture.jsonl`，报告在 `report.json` 标出来源。Unity 的启动日志在 `unity_batch.log`。

| 字段 | 含义 |
| --- | --- |
| `unity_value_deg` | Unity 虚拟关节相对预览零位的角度 |
| `fixture_input_deg` | 独立 C# 测试向发送端注入的角度。同一记录的 Unity 值为空 |
| `command_value_deg` | 要发送的关节相对偏移。保持事件的记录为空 |
| `measured_value_deg` | 实机编码器角度。离线记录为空 |
| `mock_encoder_deg` | 模拟接收器的绝对角度 |
| `command_unix_us` | Unity 组装命令的 UTC 微秒时间 |
| `received_unix_us` | 接收器取到消息的 UTC 微秒时间 |
| `mock_confirmed_unix_us` | 本机接收器接受偏移或执行模拟保持的时间 |

`received_unix_us − command_unix_us` 是同一台电脑的单程环回测量。实机需要记录机械臂侧的接收时间、SDK 确认时间和编码器读数。跨电脑需测量时钟偏差与不确定度，按照现有驱动可提供的消息标识配对。机械臂侧保留本地日志即可，Unity 侧保持单向发送。

## 实机接入与验收

当前实机路径待机械臂型号、控制器型号和厂家驱动资料确定。ROS 主机要运行 rosbridge，并由机械臂驱动使用厂商的控制接口执行目标。驱动适配要明确现有控制话题、消息类型、允许动作的那个物理关节及角度零位。首次实机运动前，由现场人员清空工作空间，把控制器速度设到最低档，并检查独立的硬件或 SDK 急停。

停在原地依赖机械臂侧的停机保持能力。必须核实控制器的通信丢失行为，特别是拟拔的网线同时承载 SDK 到控制器的通信时。接收端应在命令超时时取消未完成目标并请求 SDK 停止保持。控制器侧的保持与失联超时需要按实际驱动验证，重连后的运动由现场重新使能。

实机验收包括一段 30 秒内同时看见 Unity 和实臂的拖动及松手纪录、可配对的发送与机械臂确认时间、指定链路断开后的停臂与编码器记录。可先使用本机联调记录核对三类值的字段。
