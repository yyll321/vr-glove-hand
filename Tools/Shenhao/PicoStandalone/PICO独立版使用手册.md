# Shenhao 水下场景 PICO 独立版

水下 Unity 场景运行在头显里。Windows 笔记本负责转发控制指令、显示反馈，也可以运行同一套 MuJoCo 沙箱。笔记本使用本包里的脚本和 Python 运行时即可。数据手套沿用已有的 UdexReal HandDriver。

## 首次上手

1. 解压整个 ZIP，例如 `C:\ShenhaoPico`。让 PICO 和笔记本连到互通的局域网。Windows 用 `ipconfig` 查看连接头显的网卡 IPv4，PICO 在 Wi-Fi 网络详情里查看自己的 IPv4。校园访客网的客户端隔离可能阻止两台设备互通。
2. 头显开启开发者模式和 USB 调试，用支持数据传输的 USB 线接笔记本，在头显内确认调试授权。双击 `ControlHost\Install-PICO.cmd`，填**笔记本面对 PICO 的 IPv4**和**PICO 的 Wi-Fi IPv4**。脚本会安装 APK、启动它一次并保存网关地址。出现多个 ADB 设备时，按列表选择 PICO。参考 [Android ADB 连接说明](https://developer.android.com/tools/adb)。
3. 笔记本双击 `ControlHost\Start-Sandbox.cmd`。回车沿用刚才保存的两个 IPv4。启动后会出现 MuJoCo 机械臂窗口，在浏览器打开 [本机显控](http://127.0.0.1:4173/)。网页会自动连接关节反馈。`Check-Links.cmd` 可以查看转发目的地和收包计数。
4. 戴上 PICO，在 **Shenhao Water Arm** 的操作板看到 **FEEDBACK LIVE** 和 J1–J5 后，用**右摇杆上下选项，A 键确认**。选 `Enable control`，再选 `Return to scene`。先松开右手柄侧面的 **Grip**，再按住并移动手柄。沙箱模型和浏览器会收到实际反馈。配置成功后 USB 可以拔掉，后续通信走局域网。

### 头显按键

| 操作 | 按法 |
| --- | --- |
| 在场景中立即停用，同时打开控制菜单 | 按住**左 Grip + 左 Y**，或同时按**右 A + 右 B** |
| 菜单中选择 | **右摇杆上／下**，按 **A** 确认 |
| 使能与停用 | 菜单第一项 `Enable control` 或 `Disable control` |
| 水下场景内平移与扭腕 | 菜单中选 `Return to scene`，松开再按住**右 Grip**。左右和上下的比例均为 `0.13`，前后为 `0.065`。扭腕控制 J4 |
| 结束本次位姿输入 | 松开右 Grip。J1–J4 停止续发运动指令。要同时停掉夹爪跟手，用左 Grip + 左 Y 停用 |

菜单打开时会暂停手柄的位姿运动。使能需要实时反馈和可用的头显应用焦点。每次握持从当时反馈位置建立起点。左右和上下目标位移每次最多 `24 mm`，前后 `12 mm`。机械臂伸直到行程边界时，实际能走多少取决于起始姿态。要改变笔记本的 IPv4，无需重装，重新连接 USB 后双击 `Configure-PICO.cmd` 更新。

## 手套接入

1. 在笔记本运行 HandDriver，配对和校准手套。将它的 **Unity/UDP 输出目的地**填成 **PICO Wi-Fi IPv4**，端口 `5555`。头显中保留了原场景的手套 UDP 接收和 J5 回传闭环。
2. `Install-PICO.cmd` 或 `Configure-PICO.cmd` 会提示输入 J5 张开角和闭合角。沙箱可填 `0,400`，实机用本机经确认的开闭角。输入 `off` 会停用 J5 的手动和跟手操作。两角使用英文逗号分隔。APK 走正常夹爪速度配置。
3. 在头显开菜单，做张手动作并选 `Record open hand`，再握拳选 `Record fist`。完成后选 `Enable control` 和 `Turn glove follow on`。握拳闭合、张手打开。也可在使能且跟手已关闭时用 `Open gripper` 和 `Close gripper` 分别验收 J5。

## 从 MuJoCo 切到真实机械臂

1. 在头显通过左 Grip + 左 Y 停用。笔记本回到 `Start-Sandbox.cmd` 的窗口按 **Ctrl+C**，结束沙箱和这次网关会话。实机用独立的 `Start-RealArm.cmd` 启动。窗口会要求填机械臂 ROS 控制机的 IPv4；再次核对头显原来的两个 IPv4。
2. ROS 控制机应运行现场原有的电机驱动和规划器，并向**笔记本在机器人控制网上的 IP**发送五轴 UDP `14551`。可在现有 ROS 1 环境运行包内 `RobotSide\shenhao_unity_udp.launch`，参数 `windows_ip` 填笔记本在控制网上的地址。该启动文件仅配置 UDP 节点。用 `rostopic hz /erob_joint_state_real` 确认底层真实反馈在线。若笔记本用 Wi-Fi 连 PICO、有线连机器人，这两处笔记本 IPv4 可能不同。
3. 网页核对五个角度和现场实测一致后，再到头显确认 `FEEDBACK LIVE` 并手动使能。先用小位移逐轴核对方向。需要操作夹爪时重新运行 `Configure-PICO.cmd` 录入实机 J5 标定角。紧急情况用设备自己的物理急停。

## 通讯接口

| 路径 | 端口与数据 |
| --- | --- |
| PICO APK → 笔记本网关 | UDP `14560`，28 字节小端 `<ii5f`。首两个 int32 为 `arm=5`、`mode=1`，之后为 J1–J5 五个速度量。笔记本只接受配置的 PICO IP |
| 笔记本网关 → PICO APK | UDP `14561`，52 字节小端 `<i5f5fif`。含五轴位置（°）、电流（mA）、夹爪状态和力。头显只接受设置的笔记本 IPv4 |
| 笔记本网关 ↔ MuJoCo／实机 | 命令 UDP `14550`，反馈 UDP `14551`。MuJoCo 走本机；实机填写 ROS 控制机 IPv4 |
| 笔记本浏览器 ↔ 网关 | HTTP `127.0.0.1:4173`，WebSocket `127.0.0.1:9000/state`。浏览器显示状态，控制来自头显 |
| HandDriver → PICO APK | UDP `5555`，UTF-8 JSON，每帧包含角色、指关节通道名和角度 |

## 排查

- **头显显示等待反馈。** 先看 `Check-Links.cmd`。若笔记本没有收到机械臂反馈，检查 MuJoCo 或 ROS 从端。若笔记本已有反馈，检查 PICO 的 IPv4、头显里保存的笔记本 IPv4、Wi-Fi 是否互通。Windows 防火墙允许运行包内 `Python\python.exe` 的网关在控制网接收来自 PICO 的 UDP `14560`，以及来自真实控制机的 UDP `14551`。
- **只能动头显中的本地模型。** 看头显操作板是否已有 J1–J5 及 `ENABLED`，关闭菜单后松开右 Grip 再按住。网关动作超时会发零速，重新使能会重新发一帧零指令。
- **UDP 端口被占用。** 同一台笔记本打开一个控制网关。退出旧版 Unity 直连演示、旧的显控网关和重复的沙箱进程。浏览器只需一个状态通道。
- **J5 不跟手。** 核对 HandDriver 的目标为 PICO IPv4 和 UDP `5555`，再确认头显已设置 J5 行程、完成张手和握拳标定并启用跟手。
- **安装器找不到头显。** 确认 USB 线支持数据、头显里点了允许调试。需要时使用已安装的 PICO Developer Center 检查 USB 驱动。
- **看到水下场景但没有控制板。** 在头显应用库打开 `Shenhao Water Arm`，启动时会看到 `Shenhao 0.2`。可用右手柄同时按 A+B 打开；USB 连上后双击 `Diagnose-PICO.cmd`，可以查看安装版本、前台应用以及菜单/UDP 回包日志。
