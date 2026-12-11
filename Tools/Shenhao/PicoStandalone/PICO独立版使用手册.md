# Shenhao PICO 独立版使用手册

## 换到笔记本的最快流程

**头显已安装 0.3 时，可以保留现有 APK。** 换电脑时，先用 USB 更新头显保存的网关地址，再在笔记本启动沙箱。头显菜单标题可和包内 `版本清单.json` 的 `apk_version` 核对。首次安装或头显版本较旧时，按下一节安装。新版显控已经随包提供，由沙箱启动脚本一并启动。

1. **完整解压。** 把 ZIP 复制到笔记本的本地磁盘并解压，进入解压后的 `Shenhao-PICO-Standalone` 文件夹。里面可以看到 APK、`ControlHost`、`RobotSide` 和本手册。如果原电脑仍在使用沙箱，先在头显停用，在原电脑的网关窗口按 `Ctrl+C` 结束会话。
2. **接入同一个互通的局域网。** 使用 Wi-Fi 时，先确认笔记本的 Wi-Fi 开关已打开，两台设备接入同一路由器。笔记本也可用同一路由器的网线。笔记本在 PowerShell 运行 `ipconfig`，查看连接该网络的网卡 IPv4。PICO 打开 **设置 → WLAN → 当前已连接的网络详情**，查看头显自己的 IP 地址。
3. **用 USB 配置头显。** 用数据线把 PICO 接到笔记本，在头显里允许这台电脑 USB 调试。双击新包内的 `ControlHost\Configure-PICO.cmd`，用刚查到的两个 IPv4 核对并填写地址。第一次验证手臂时，J5 填 `off`。看到“头显已启动”后进入下一步。换电脑或任一端的 IP 变化时，重做这一步。
4. **启动 MuJoCo 和显控。** 双击同一目录的 `ControlHost\Start-Sandbox.cmd`，核对两个默认地址，分别按回车确认。保留启动窗口和 MuJoCo 窗口。笔记本浏览器打开显控，页面会自动连接，显示 **PICO 头显 控制 · 网页监视** 和 J1–J5 的位置、电流。此时网页负责监视，控制输入来自头显。[打开笔记本本机显控](http://127.0.0.1:4173/)
5. **使能后试一个小动作。** 在头显确认 **FEEDBACK LIVE**。如果菜单收起，同时按 **右 A+B** 或 **左 Grip+左 Y** 打开。使用右摇杆选 `Enable control` 和 `Return to scene`，每次按一下 A 并松开确认。先松开右 Grip，再按住并把手柄向侧面小幅平移。松开右 Grip 结束本次输入。需要停用时，按任一菜单组合键。
6. **验收。** 观察 MuJoCo 的机械臂和网页的 J1–J5 角度，两处都应随操作变化。双击 `ControlHost\Check-Links.cmd`，确认“有效反馈 True”，并在操作前后检查“收到 PICO 命令”计数是否增加。头显刚收到反馈时可能先发一帧零速确认，机械臂随操作移动才算验收通过。完成后可拔掉 USB，运动指令和反馈走局域网。

## 首次安装或更新头显时

完整包自带 `Shenhao-WaterArm-PICO.apk`、ADB、Windows Python、MuJoCo 和显控。PICO 开启开发者模式及 USB 调试后，用数据线接笔记本并确认授权，然后双击 `ControlHost\Install-PICO.cmd`。输入当前地址，看到 `Success` 和“头显已启动”后，戴上头显打开 **Shenhao Water Arm**，确认菜单标题与 `版本清单.json` 一致。然后从上面第 4 步启动沙箱。如果需要先查版本，把头显接上 USB 后运行 `ControlHost\Diagnose-PICO.cmd`。

### 配置和安装窗口的填写方式

| 窗口提示 | 填写内容 |
| --- | --- |
| 笔记本连接 PICO 的网卡 IPv4 | 这次负责运行沙箱或网关的网卡 IPv4。使用笔记本 Wi-Fi 联调时，填写笔记本 Wi-Fi 网卡的地址 |
| PICO Wi-Fi IPv4 | 戴着的 PICO 头显的局域网 IPv4。窗口带默认值时，和头显的 Wi-Fi 详情核对后再回车 |
| J5 张开角,闭合角 | 只测试臂运动时输入 `off`。准备测试 MuJoCo 夹爪时输入 `0,400` |

## 需要测手套和夹爪时

1. 先停用头显的控制。在这台 Windows 电脑上运行 HandDriver，配对和校准手套，把 Unity/UDP 输出地址设为 **PICO Wi-Fi IPv4**，端口填 `5555`。
2. 用 `ControlHost\Configure-PICO.cmd` 更新 J5 行程。MuJoCo 使用 `0,400`，两角用英文逗号分隔。实机使用现场确认的开闭角。
3. 在头显菜单里先张手并选 `Record open hand`，再握拳并选 `Record fist`。看到 **FEEDBACK LIVE** 后选 `Enable control` 和 `Turn glove follow on`。握拳应闭合夹爪，张手应打开。测试手动夹爪时，关闭跟手后分别选 `Open gripper` 和 `Close gripper`。

## 排查顺序

| 看到的现象 | 下一步 |
| --- | --- |
| 配置或安装脚本说 ADB 没有已授权设备 | 换可传数据的 USB 线，确认开启 USB 调试，戴上头显确认这台笔记本的调试授权 |
| 水下场景启动了，但看不到控制菜单 | 在应用库打开 **Shenhao Water Arm**，同时按右 A+B。仍看不到时，连接 USB 后运行 `ControlHost\Diagnose-PICO.cmd`，核对安装版本与本目录版本、前台应用和 `headset menu ready` |
| 网页没显示关节数据 | 保持 `Start-Sandbox.cmd` 窗口运行，在电脑浏览器按 `Ctrl+F5`。用 `Check-Links.cmd` 查看“有效反馈”。为 False 时从启动窗口检查 MuJoCo 和 UDP 14551 |
| 网页有五轴数据，头显显示 `WAITING FOR FEEDBACK` 或提示 `Wait for fresh robot feedback from the laptop` | 网页有数据说明 MuJoCo 已把反馈传到笔记本。接下来检查笔记本 Wi-Fi 是否开启、两台设备是否互通，尤其注意访客 Wi-Fi 的设备隔离。核对 `Check-Links.cmd` 显示的两个 IP，停掉沙箱，接 USB 用 `Configure-PICO.cmd` 写入当前地址，然后重启沙箱。若 Windows 防火墙弹出提示，按实验网络配置允许包内 `ControlHost\Python\python.exe` 接收 PICO 的 UDP 指令 |
| 头显有反馈，但 MuJoCo 没动 | 重新选 `Enable control`，选 `Return to scene` 后松开再按住右 Grip。运行 `Check-Links.cmd` 查看 “收到 PICO 命令” 是否增加 |
| 报端口占用 | 退出旧沙箱、Unity 直连演示或单独运行的显控网关，再启动一份 `Start-Sandbox.cmd` |
| 启动窗口的“使用显控目录”指向旧版外部目录 | 如果以前设置过 `SHENHAO_UI_ROOT`，清除旧设置后重启。新包正常使用解压目录下的 `ControlHost\ManipulatorUI` |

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
