# Shenhao PICO 独立版使用手册

先在当前这台 Windows 电脑上跑通 **PICO → 网关 → MuJoCo → PICO 与网页反馈**。确认机械臂动起来之后，再把整个目录复制到笔记本。

## 本机第一次使用

1. **准备电脑和头显。** 电脑和 PICO 连到互通的局域网。在电脑上运行 `ipconfig`，记下连接 PICO 的网卡 IPv4。到头显的 Wi-Fi 网络详情里查看 **PICO 自己的 IPv4**。换电脑或换网络时重新查看这两个地址。
2. **用 USB 安装 APK。** 在 PICO 开启开发者模式和 USB 调试，用能传数据的 USB 线连接电脑。在头显里允许 USB 调试。双击本目录下的 `ControlHost\Install-PICO.cmd`，按窗口提示输入两个 IPv4。第一次验证机械臂时，J5 开闭角输入 `off`。看到 `Success` 和“头显已启动”，戴上头显确认应用 **Shenhao Water Arm**。菜单标题的版本应与目录里 `版本清单.json` 的 `apk_version` 一致。菜单在等待网络反馈时也会显示。
3. **启动 MuJoCo 和显控。** 双击 `ControlHost\Start-Sandbox.cmd`。核对窗口提示的两个 IPv4，正确就按回车沿用，有变化就输入当前值。保持命令窗口和 MuJoCo 窗口运行。等网页显示 J1–J5 的位置和电流。浏览器没有可用的 WebGL 时也可以看关节数据。[打开本机显控](http://127.0.0.1:4173/)
4. **戴上 PICO 启用并试一下运动。** 如果菜单收起，同时按 **右手柄 A+B** 或 **左 Grip+左 Y** 打开。看到 **FEEDBACK LIVE** 后，用右摇杆上下选 `Enable control`，按一下 A 并松开确认。接着选 `Return to scene` 返回场景。先松开右侧 Grip，再按住它，把握着的手柄向左右或上下轻移一点。松开右 Grip 结束本次位姿输入。需要停用控制时，重新按菜单组合键。
5. **确认本机跑通。** 观察 MuJoCo 中的机械臂以及网页的关节角度。两处都随操作变化，再双击 `ControlHost\Check-Links.cmd`。看到“有效反馈 True”和“收到 PICO 命令”大于 0，即可进入笔记本迁移。仅看到头显里的水下模型移动时，继续检查本手册的排查表。

### 安装时怎样填写

| 安装窗口提示 | 填写内容 |
| --- | --- |
| 笔记本连接 PICO 的网卡 IPv4 | 当前负责运行沙箱或网关的 Windows 电脑的局域网 IPv4。当前在台式机测试就填台式机的地址 |
| PICO Wi-Fi IPv4 | 戴着的 PICO 头显的局域网 IPv4。窗口带默认值时，和头显的 Wi-Fi 详情核对后再回车 |
| J5 张开角,闭合角 | 只测试臂运动时输入 `off`。准备测试 MuJoCo 夹爪时输入 `0,400` |

USB 用于安装和配置。完成本机验收后，控制与反馈可以通过局域网继续运行。头显里打开 **Shenhao Water Arm**，应用回到前台并显示 **FEEDBACK LIVE** 时再使能。

## 本机通过后迁移到笔记本

1. 在头显里用菜单组合键停用控制。在本机网关窗口按 `Ctrl+C`，关闭这次沙箱会话。
2. 把 **整个 Shenhao PICO 独立版目录**复制到笔记本。根目录里应能看到 APK、`ControlHost`、`RobotSide` 和本手册。笔记本用目录自带的 Python 和 ADB。
3. 让笔记本和 PICO 连到互通的局域网，查询这次的两个 IPv4。把 PICO 通过 USB 接到笔记本，双击笔记本这份目录里的 `ControlHost\Configure-PICO.cmd`，录入笔记本和头显的当前地址。它会更新并启动头显中已安装的应用。首次安装或补装应用时用 `Install-PICO.cmd`。
4. 在笔记本重做上面的“启动 MuJoCo 和显控”“戴上 PICO 启用并试一下运动”“确认本机跑通”三步。若 Windows 防火墙弹出授权提示，按当前实验局域网的网络配置允许包内 `Python\python.exe` 接收 PICO 的 UDP 指令。

## 需要测手套和夹爪时

1. 先停用头显的控制。在这台 Windows 电脑上运行 HandDriver，配对和校准手套，把 Unity/UDP 输出地址设为 **PICO Wi-Fi IPv4**，端口填 `5555`。
2. 用 `ControlHost\Configure-PICO.cmd` 更新 J5 行程。MuJoCo 使用 `0,400`，两角用英文逗号分隔。实机使用现场确认的开闭角。
3. 在头显菜单里先张手并选 `Record open hand`，再握拳并选 `Record fist`。看到 **FEEDBACK LIVE** 后选 `Enable control` 和 `Turn glove follow on`。握拳应闭合夹爪，张手应打开。测试手动夹爪时，关闭跟手后分别选 `Open gripper` 和 `Close gripper`。

## 排查顺序

| 看到的现象 | 下一步 |
| --- | --- |
| 安装脚本说 ADB 没有已授权设备 | 换可传数据的 USB 线，确认开启 USB 调试，戴上头显确认电脑的调试授权 |
| 水下场景启动了，但看不到控制菜单 | 在应用库打开 **Shenhao Water Arm**，同时按右 A+B。仍看不到时，连接 USB 后运行 `ControlHost\Diagnose-PICO.cmd`，核对安装版本与本目录版本、前台应用和 `headset menu ready` |
| 网页没显示关节数据 | 保持 `Start-Sandbox.cmd` 窗口运行，在电脑浏览器按 `Ctrl+F5`。用 `Check-Links.cmd` 查看“有效反馈”。为 False 时从启动窗口检查 MuJoCo 和 UDP 14551 |
| 网页有五轴数据，头显却显示 `WAITING FOR FEEDBACK` | 比对 `Check-Links.cmd` 列出的目标 IP 和两台设备的当前地址。必要时用 `Configure-PICO.cmd` 重设，检查网络是否隔离客户端，再用 `Diagnose-PICO.cmd` 查看头显日志 |
| 头显有反馈，但 MuJoCo 没动 | 重新选 `Enable control`，选 `Return to scene` 后松开再按住右 Grip。运行 `Check-Links.cmd` 查看 “收到 PICO 命令” 是否增加 |
| 报端口占用 | 退出旧的沙箱、Unity 直连演示或网关，再启动一份 `Start-Sandbox.cmd` |

`Diagnose-PICO.cmd` 可读出安装版本、当前应用和最近的菜单／网络日志。出现 `fresh joint feedback and neutral reply` 时，说明头显收到了关节反馈并发出了零速确认。电脑端的收包计数可用 `Check-Links.cmd` 核对。

## 通信接口

| 路径 | 协议和端口 |
| --- | --- |
| PICO → Windows 网关 | UDP `14560`，28 字节小端帧，含机械臂 ID、命令模式和五个分量 |
| Windows 网关 → PICO | UDP `14561`，52 字节小端帧，含 J1–J5 位置（度）、电流（mA）、夹爪状态和力 |
| Windows 网关 ↔ MuJoCo 或机械臂控制机 | 命令 UDP `14550`、反馈 UDP `14551`。沙箱在本机回环运行 |
| 电脑浏览器 ↔ 网关 | HTTP `127.0.0.1:4173`、WebSocket `127.0.0.1:9000/state`。显示实时关节状态 |
| HandDriver → PICO | UDP `5555`，UTF-8 JSON 手套帧 |

笔记本的 MuJoCo 联调通过后，可以使用同目录的 `ControlHost\Start-RealArm.cmd` 配置 ROS 机械臂控制机地址。先在头显停用并关闭 `Start-Sandbox.cmd` 会话。机器人侧的 UDP 节点启动文件位于 `RobotSide\shenhao_unity_udp.launch`，其中 `windows_ip` 使用笔记本在**机器人控制网**的地址。现场先核对关节反馈、J5 行程及物理急停，再使能。
