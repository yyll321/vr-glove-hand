# Shenhao Unity 端安装说明

适用于把已验收的 Unity 控制端迁移到另一台 Windows 电脑。机械臂 UDP 帧沿用 Shenhao 原协议。

## 导入与打开

1. 打开 Unity 2022.3 LTS 工程。原工程使用 `2022.3.15f1c1`。在 Unity 选择 **Assets → Import Package → Custom Package**，选取 `Shenhao-Unity-Controls.unitypackage` 并导入其中的文件。
2. 点 **Tools → Shenhao → Portable → Open or Create Demo**，会在目标工程创建并打开独立的 `Assets/Shenhao/Scenes/ShenhaoPortable.unity`。点 Play，在 Game 视图用 **反馈已连接** 核对通信，再 **使能控制**。
3. 使用 PICO 时，在目标机安装并配置与你的设备匹配的 PICO Unity SDK 和串流服务，使 Unity Play 模式能读到左右两个 XR 手柄。当前原工程的 Windows 预览路径用已有 PICO Live Preview、Windows Standalone 与 Direct3D 11。控制脚本读取 Unity XR，项目启用 Input System 时也支持相应的 XR 手柄输入。
4. 使用手套时，在 Windows 运行 HandDriver 并启动 UDP 输出。Unity 点 **接收 UDP 5555**，若该端口已被占用，点 **改用 UDP 15555**。HandDriver 的输出 IP 指向运行 Unity 的机器，端口与面板一致。收到完整帧后依次标定张手与握拳。

## 连接沙箱或实机

- **同一台 PC 运行沙箱和 Unity**。示例默认指向 `127.0.0.1:14550` 并监听 UDP `14551`。从源码取得 `Sim/MuJoCo/Shenhao/`，安装该目录 `requirements.txt` 的 Python 依赖，再运行 `python -B sandbox.py --source '原 Catkin 工作空间路径'`。沙箱运行时读取该工作空间中的 URDF 和 CAD。保持 Unity 独占反馈端口。
- **通过局域网接入沙箱**。在仿真机给 `sandbox.py` 传入 `--bind 0.0.0.0 --feedback-mode fixed --feedback-host <Unity机的IPv4>`。Unity 的 `ShenhaoArmController → Arm IPv4` 填仿真机地址。允许仿真机入站 UDP `14550`、Unity 机入站 UDP `14551`。
- **接实机**。退出沙箱后，将 `Arm IPv4` 改为运行原 ROS `remote_communicator` 的主机地址，设置它把 UDP `14551` 发给这台 Unity 电脑。先核对反馈、零位、方向及实际夹爪限位，再按实机流程低速点动。若连的是通向实机的本机端口转发，关闭 `Use Sandbox Grip Profile`。

## 操控

点 **使能控制**，两根摇杆回中后按住右手握持键，左摇杆横向／纵向控制 J1／J2，右摇杆横向／纵向控制 J3／J4。松开握持键就结束手柄点动。J5 由手套或面板上的 **闭合**、**打开** 控制。佩戴同一只手套握住手柄时，可以先验证 J1–J4，再松开握持键验证 J5。

该包提供 Unity 控制脚本、干净示例生成器和本说明。Python 沙箱、原机械臂 CAD、PICO SDK／串流程序、HandDriver 和 ROS 端由其各自的安装来源提供。PICO 原生独立 APK 和头显内操作面板需要另行验收。
