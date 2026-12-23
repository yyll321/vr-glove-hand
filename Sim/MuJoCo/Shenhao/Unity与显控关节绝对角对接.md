# Unity 与显控的 J1–J5 绝对角闭环

本文介绍显控网关。若要直接连接机械臂主机的 ROS1，请看 [Unity 与 ROS-TCP 手柄遥操作](Unity与ROS-TCP手柄遥操作.md)，两条控制路径分开使用。

## 先在本机跑通

1. 在 Unity 工程根目录打开 PowerShell。以下命令使用本机已有的 Python 和新版显控，会启动显控、网关和本机 MuJoCo。

   ~~~powershell
   & 'D:\博科\Shenhao-PICO-Standalone-0.2\ControlHost\Python\python.exe' -B -X utf8 '.\Sim\MuJoCo\Shenhao\manipulator_absolute_link.py' --ui-root 'D:\博科\ManipulatorUI_1209dev' --three-module 'D:\博科\Shenhao-PICO-Standalone-0.2\ControlHost\ManipulatorUI\vendor\three.module.js'
   ~~~

2. 保留启动窗口和 MuJoCo 窗口。浏览器应显示五轴关节角和 **Unity 绝对角 控制 · 网页监视**。[打开本机显控](http://127.0.0.1:4263/)
3. 在 Unity 2022.3.15f1c1 打开场景 `Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity`。退出 Play 模式，在 Hierarchy 选中 **Shenhao Manipulator Link**。在 **Underwater Shenhao Pose Bridge** 勾选 **Use Manipulator Absolute**。本机 Play 使用 **Manipulator Gateway** `127.0.0.1`、**Manipulator Command Port** `14660`、**Manipulator Feedback Port** `14661`。两个新组件会随场景控制桥自动载入。
4. 接好 Unity 当前使用的 XR 手柄输入，进入 Play。点击 Game 视图，在 **Shenhao 机械臂** 面板点击 **连接反馈 → 使能控制**。先松开右 Grip，再按住并小幅平移手柄。平移控制 J1–J3，绕手柄前轴扭转控制 J4。观察 MuJoCo、网页实测角和 Unity 是否同步，松开 Grip 后手臂应停止追随。
5. 验收 J5 时，在退出 Play 后勾选 **Configure Absolute Gripper**。MuJoCo 的 **Absolute Gripper Open Degrees** 填 `0`，**Absolute Gripper Closed Degrees** 填 `400`。回到 Play，连接、使能后使用面板的 **张开／闭合**，或接入手套，标定张手、握拳后开启跟手。手套停止提供有效帧时，J5 保持当前角。整次联调结束后先停用控制，再退出 Play，最后在网关终端按 `Ctrl+C`。[网关诊断](http://127.0.0.1:4263/api/unity-link)

诊断中的 `feedback_fresh=true` 表示网关收到兼容的机械臂反馈。按住 Grip 移动时，`command_frames` 应增加，`target` 是网关实际下发的目标角，`actual` 是机械臂回传角。释放且夹爪也空闲后，`active` 回到 `false`。

## 从显控到机械臂的实际接口

新版显控是 `D:\博科\ManipulatorUI_1209dev` 外层目录。`src/main.js` 的 **关节绝对** 表单按 q1 到 q5 收集以度计的有符号角度，并通过 `/command` 发送 `type=control, mode=joint_abs, robotType=5, target=[q1,q2,q3,q4,q5]`。`udp_gateway.py` 的 `handle_command_text` 调用 `encode_command_frame` 和 `UDP_SENDER.send`，输出给从机的 UDP 帧是 31 字节小端序。反馈方向由 `feedback_loop` 接收从机包，解码后推送到 WebSocket `/state`。[显控表单](<D:/博科/ManipulatorUI_1209dev/src/main.js:1321>) · [发送逻辑](<D:/博科/ManipulatorUI_1209dev/udp_gateway.py:2302>) · [新版协议](<D:/博科/ManipulatorUI_1209dev/NETWORK_INTERFACES.md:367>)

| 字节偏移 | 类型 | 含义 |
| --- | --- | --- |
| 0 | 3 字节 ASCII | `ctl` |
| 3 | `int32` | `5`，五功能臂 |
| 7 | `int32` | `1`，新版 `joint_abs` |
| 11 | 五个 `float32` | J1、J2、J3、J4、J5 目标角，单位度 |

Unity 发送给网关的输入是 UDP JSON。适配器复用上述编码器和发送器，把计算所得的角度交给原显控的发包链路。运行时网页查看反馈，Unity 负责这一会话的控制输入。

~~~mermaid
flowchart LR
    hand["手柄和手套"] --> solver["Unity 求解 J1–J5"]
    solver -->|"UDP JSON 14660"| gateway["原显控编码器和发送器"]
    gateway -->|"UDP ctl/5/1"| arm["机械臂或 MuJoCo"]
    arm -->|"UDP sfb"| gateway
    gateway -->|"WebSocket /state"| receiver["Unity 实测角与场景模型"]
    gateway -->|"WebSocket /state"| browser["显控网页"]
    receiver --> solver
~~~

| 路径 | 沙箱 | 实机 |
| --- | --- | --- |
| Unity → 显控网关 | UDP `14660`，JSON 目标角和会话序号 | 相同 |
| 显控网关 → 从机 | UDP `14650`，原生 `ctl/5/1` | 默认 UDP `14550`，相同编码 |
| 从机 → 显控网关 | UDP `14651`，原生 `sfb` | 默认 UDP `14551`，原生 `sfb` |
| 显控网关 → Unity | WebSocket/TCP `14661/state`，`joint_position` 为五个实测角 | 相同 |
| 监视页及诊断 | HTTP `127.0.0.1:4263`，浏览器也订阅 `/state` | 相同 |

## 两个 Unity 脚本如何工作

1. **`ShenhaoJointAbsoluteInput.cs` 计算并发送目标。** 按 Grip 时，它从实测 J1–J4 建立控制起点。手柄在 Unity 跟踪空间里的相对位移按水下场景现有比例映射到机械臂基座坐标。`ShenhaoSpatialPose` 以最近实测角为种子选择接近当前姿态的逆解，得到 J1–J3。手柄滚转生成 J4，夹爪命令或手套状态生成 J5。夹爪空闲时由网关按实测 J5 保持开度。发送端以约 30 Hz 提交绝对角请求。[位姿求解](../../../Assets/Shenhao/Runtime/ShenhaoSpatialPose.cs) · [绝对角发送脚本](../../../Assets/Shenhao/Runtime/ShenhaoJointAbsoluteInput.cs)
2. **`ShenhaoJointFeedbackReceiver.cs` 接收实测角。** 它在后台订阅显控的 `/state`，只把带兼容协议标记和递增序号的五轴反馈交给 Unity。场景用回传 J1–J4 更新机械臂模型，面板显示回传 J1–J5。下一次握持从最新实际位置开始。Unity 用本机单调时钟判断反馈年龄，网关也用自己的单调时钟核验 Unity 引用的反馈帧。[实际角接收脚本](../../../Assets/Shenhao/Runtime/ShenhaoJointFeedbackReceiver.cs)
3. **网关限幅并执行停机逻辑。** 网关按每轴范围、目标变化率和实际角领先量限制下发目标。松开 Grip 会让臂轴保持回传位置，正在执行的独立夹爪请求仍可以完成。控制窗口失焦、运动中跟踪中断或正常退出时，Unity 释放控制权。网关在命令或反馈超过 250 ms 时撤销旧会话，尝试用近期实测角发保持帧，丢弃迟到的旧会话命令。再次启用时，需要新鲜反馈和新的握持。沙箱从机也会在命令流中断时根据本地角度保持位置。[适配网关](manipulator_absolute_link.py)

`unity_accepted_seq` 表示网关已把指令写入 UDP。达到目标要看实际反馈与下发目标的差。反馈年龄是 Unity 最近收到一帧的时间，动作时延需从指令发送到首次观察到相应关节变化单独测量。

跟踪位置可以理解成 `末端目标 = 握住 Grip 时的实际末端位置 + 限幅后的手柄相对位移`。Unity 每次求解都以最近反馈的关节角选解，尽量沿着当前姿态移动。网关收到目标后，只有输入引用的反馈序号仍在有效时间内、会话匹配且指令序号递增，才允许继续下发。独立的臂轴和夹爪标记让松手时可以保持臂轴，同时让已发起的夹爪动作继续。

## 换成 PICO 真机输入

1. 保存勾选了 **Use Manipulator Absolute** 的场景，使用 **Tools → Shenhao → Build Standalone PICO APK** 重新构建并安装本次生成的 APK。构建输出位于工程里的 `Builds/PICO/Shenhao-WaterArm-PICO.apk`。以前打包的 0.3 APK 使用速度链路。构建工具默认也使用 0.3 版本名，请用本次构建的文件确认安装来源。[PICO 构建入口](../../../Assets/Underwater/Editor/BuildShenhaoPico.cs)
2. 笔记本和 PICO 接入同一可互通的局域网。用 USB 为新应用配置笔记本的网卡 IPv4。原来的 `Configure-PICO.cmd` 仍可写入应用使用的 `shenhao_gateway`，先测手臂时 J5 设为 `off`。
3. 在第 1 节的启动命令末尾加 `--unity-bind 笔记本网卡IPv4 --unity-host PICO的IPv4`。Unity UDP 与 WebSocket 使用笔记本网卡地址，浏览器继续访问笔记本自己的 `127.0.0.1:4263`。如果 Windows 防火墙拦截此链路，按实验网络配置允许指定 PICO 访问 UDP 14660 和 TCP 14661。
4. 戴上头显，等菜单出现 **FEEDBACK LIVE**，选 **Enable control → Return to scene**，再松开并按住右 Grip 操作。`feedback_fresh=true` 但 `command_frames` 始终为零时，核对 APK 构建方式、头显配置的笔记本 IP 和网关的 `--unity-host`。

## 接入实际机械臂

本机存档 `D:\博科\shenhao_new_ws` 的从机代码读取无 `ctl` 帧头的旧包，模式 `1` 是关节速度。原来的 0.3 ZIP 与该协议搭配。新版显控的五个绝对角要求现场从机及其下游规划器支持 **`ctl/5/1` 作为关节绝对位置**，并发送配套的 `sfb`。现场可先独立验证新版原显控的 **关节绝对**，确认目标角、正负方向、零位和实测角，再退出原显控会话，改由 Unity 作为输入源。[存档从机协议](<D:/博科/shenhao_new_ws/shenhao_new_ws/src/remote_communicator/README.md:83>)

使用现场确认过的五轴限制文件。它是一个 JSON 对象，以下每个字段都是按 J1–J5 顺序排列的五个实测或控制机确认过的数字。

| 字段 | 含义 |
| --- | --- |
| `min_deg`、`max_deg` | 每轴允许的最小、最大目标角 |
| `max_deg_s` | 每轴下发目标角的最大变化速率 |
| `max_follow_error_deg` | 每轴目标最多领先实测角的量 |

在第一节启动命令上加 `--robot-host 从机IPv4 --limits 已核对的五轴配置.json` 就会切换到实机通信，端口默认采用 `14550/14551`。从机的反馈目的地址设置为电脑在**机械臂控制网**上的地址。从机发送反馈后，先在诊断中核对 `feedback_encoding=sfb-le` 或 `sfb-be`、`feedback_fresh=true` 和正确的五个角度，再验证小幅运动和松手保持。现场还需验证从机自身的命令超时和物理急停，以覆盖网关与机械臂之间的链路中断。

## 本机验收记录

使用测试客户端发送绝对目标 `[2.0, -1.7, 1.6, 2.0, 15.0]°`，从 MuJoCo 经原显控 `/state` 收到 `[2.00, -1.70, 1.60, 2.05, 15.00]°`。回归还覆盖旧速度协议、松手保持、命令或反馈超时、重复序号和旧会话拦截。新脚本已用 Unity 自带的 Roslyn 验证 Editor 和 Android 两套源码编译。当前电脑的 Unity 编辑器许可证不可用，使用实机手柄的 Play 验收和现场机械臂联调仍需要在对应设备上完成。[网关测试](test_manipulator_absolute.py) · [MuJoCo 测试](test_sandbox.py)

## 参考工程

- Unity Robotics Hub 的 Pick-and-Place 示例用独立的发布与订阅通道连接 Unity 和 ROS。本工程沿用显控已有的 WebSocket 反馈，并按示例采用 Unity 右／上／前到机器人前／左／上的坐标转换。[Unity Robotics Hub](https://github.com/Unity-Technologies/Unity-Robotics-Hub/blob/main/tutorials/pick_and_place/2_ros_tcp.md)
- MoveIt Servo 对关节目标施加运动限制，并有输入超时设置。这里在网关应用对应的范围、变化率、领先量与超时检查。[MoveIt Servo](https://moveit.picknik.ai/main/doc/examples/realtime_servo/realtime_servo_tutorial.html) · [超时参数](https://github.com/moveit/moveit2/blob/main/moveit_ros/moveit_servo/config/servo_parameters.yaml)
- ROS 2 Joint Trajectory Controller 将目标位置和实测状态分别处理。这里也将两者都保留在诊断上，供检查执行误差。[ROS 2 Joint Trajectory Controller](https://control.ros.org/jazzy/doc/ros2_controllers/joint_trajectory_controller/doc/userdoc.html)
