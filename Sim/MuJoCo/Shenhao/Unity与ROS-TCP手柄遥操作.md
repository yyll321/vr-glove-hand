# 用手柄局部位姿控制 arm5，经过 ROS-TCP 回读关节角

**建议选择握持期间的相对位姿，发送绝对关节目标。** 握住右 Grip 的瞬间同时记录手柄位姿和实测关节角。手柄往前挪，机器人从当前点往前走一点。松开后可把手搬回舒服的位置，再握住接着走。手停住，目标就停住，机器人可能还需短时间追上目标。松开 Grip 撤销手臂运动请求，独立开启的手套跟随仍可操作 J5。结束所有控制请点停用。

## 第一次先做这三步

1. 只验证坐标算法时，在 Unity 菜单选 **Tools → Shenhao → Verify ROS hand mapping (offline)**。Console 出现 `PASS Shenhao ROS hand frame` 即通过。无需 ROS、PICO、显控或实机。
2. 要看 MuJoCo 动起来，按下节启动 ROS1、仿真、主机控制节点和 TCP 端点，再打开 `UnderwaterRadarSurveyEditable`。找到 **Shenhao Manipulator Link → Underwater Shenhao Pose Bridge**，勾选 **Use Ros Tcp**，选择 **Ros Mode = Sim**，填写主机 IPv4 和端口 10000。保持 **Configure Absolute Gripper** 关闭，先测手臂。
3. Unity 进入 Play，点 **连接反馈**。第一帧应接近 `[12, -25, 38, 17, 60]°`。再点 **使能控制**，保持窗口焦点，先松开再握住右 Grip。沿手柄正前方缓慢移动约 5 cm，再原地扭腕约 2°。观察 J1–J3 和 J4 分别变化。Unity 显示实测角，MuJoCo 显示机械臂运动。松手后把手搬回，确认不会带着机械臂往回跑。

**已有场景默认保持旧模式。** 勾选 ROS 后它优先于显控绝对角和旧 UDP。取消 ROS 勾选即可按原配置使用 [显控网关](Unity与显控关节绝对角对接.md)。切换模式请先退出 Play。ROS 路径不需要启动网页、UDP 网关或原 planner，也不依赖 14550、14660、14661 端口。

## ROS1 主机如何启动

假定 ROS1 Noetic 工作空间在 `~/shenhao_new_ws`，其中直接包含 `src/arm5_urdf`。把本项目的 `Sim/MuJoCo/Shenhao` **整个文件夹**复制到主机 `~/Shenhao`。下列命令均在 Linux 主机执行。仿真使用与实机隔离的 ROS master。示例把 ROS 节点集中在一台主机，Unity 只访问 TCP 端点。

### 1. 准备依赖

项目已固定 Unity ROS-TCP-Connector 0.7 系列。主机使用 Unity 官方 [ROS1 Endpoint](https://github.com/Unity-Technologies/ROS-TCP-Endpoint/tree/main)，若 `rospack find ros_tcp_endpoint` 已能找到兼容版本，可跳过克隆。新建独立 catkin 覆盖工作空间可避免改动厂商源码。

~~~bash
source /opt/ros/noetic/setup.bash
source ~/shenhao_new_ws/devel/setup.bash
mkdir -p ~/vr_ros_ws/src
cd ~/vr_ros_ws
git clone --depth 1 --branch main https://github.com/Unity-Technologies/ROS-TCP-Endpoint.git src/ROS-TCP-Endpoint
catkin_make
source devel/setup.bash
rospack find ros_tcp_endpoint
python3 -c "import rospy, numpy, sensor_msgs.msg, std_msgs.msg, geometry_msgs.msg"
~~~

运行仿真还要让同一个 Python 能导入 MuJoCo。已有可用环境可以直接复用。Noetic 常见的 Python 3.8 可在独立虚拟环境尝试 [MuJoCo 3.1.6](https://pypi.org/project/mujoco/3.1.6/)，该版本有 CPython 3.8 安装包。以下是兼容性建议，尚未在现场 Linux 上跑过。

~~~bash
python3 -m venv --system-site-packages ~/vr_ros_ws/sim-env
source ~/vr_ros_ws/sim-env/bin/activate
python -m pip install "numpy==1.24.4" "mujoco==3.1.6"
python -c "import rospy, mujoco, numpy; print(mujoco.__version__)"
~~~

### 2. 按顺序开四个终端

每个终端先执行以下初始化。若工作空间不同，先调整路径。

~~~bash
source /opt/ros/noetic/setup.bash
source ~/shenhao_new_ws/devel/setup.bash
source ~/vr_ros_ws/devel/setup.bash
cd ~/Shenhao
~~~

**终端一** 运行 `roscore`。如果已有隔离的仿真 master，直接复用。

**终端二** 启动 MuJoCo。这里要用 `ros-vr`。普通 `ros` 模式仍然用于旧版 planner，话题名称不同。如果没有图形桌面，末尾加 `--headless`。

~~~bash
source ~/vr_ros_ws/sim-env/bin/activate
python sandbox.py --transport ros-vr --source ~/shenhao_new_ws
~~~

**终端三** 运行本次新增的主机控制器。它约每 10 ms 更新一次关节控制，独立于 Unity 帧率。

~~~bash
python3 ros_joint_servo.py --mode sim
~~~

**终端四** 启动 [官方 TCP 端点](https://github.com/Unity-Technologies/ROS-TCP-Endpoint/blob/main/launch/endpoint.launch)。把示例 IP 换成此主机面向 Unity 的真实网卡 IPv4。只在受信网络内允许 Unity 设备访问这个端口。ROS1 端点能注册其他话题，应用层会话标识不提供身份认证。

~~~bash
roslaunch ros_tcp_endpoint endpoint.launch tcp_ip:=192.168.2.193 tcp_port:=10000
~~~

可另开终端检查。先看第一行有没有约 100 Hz 的关节数据，再看状态里的 `joint_position`。Unity 连上并使能以后才会有 command 数据。

~~~bash
rostopic hz /shenhao_sim/erob_joint_state_real
rostopic echo -n 1 /shenhao/vr/sim/state
rostopic echo -n 1 /shenhao/vr/sim/command
rostopic echo -n 1 /shenhao_sim/target_velocity
rostopic echo -n 1 /shenhao_sim/target_position_order
~~~

### 3. Unity 和 PICO

- Unity **Robotics → ROS Settings** 选择 ROS1。连接脚本会单独创建 ROSConnection，不要再挂另一个自动连接的 ROSConnection。若打开了 B1 只读工具，先断开它。编辑器和 ROS 主机处于不同电脑时，`127.0.0.1` 指向 Unity 自己。
- 脚本 [UnderwaterShenhaoPoseBridge.cs](../../../Assets/Underwater/Runtime/UnderwaterShenhaoPoseBridge.cs) 负责读取手柄并选择传输方式。[ShenhaoJointAbsoluteInput.cs](../../../Assets/Shenhao/Runtime/ShenhaoJointAbsoluteInput.cs) 组合五个角和开关，[ShenhaoJointFeedbackReceiver.cs](../../../Assets/Shenhao/Runtime/ShenhaoJointFeedbackReceiver.cs) 负责 ROS 发布订阅和实测角检查。无需手工重复挂载。
- 仿真单测 J5 时才勾选 **Configure Absolute Gripper**，仿真 **Open = 0°、Closed = 400°**。先试按钮，再记录张手、握拳并开启跟手。夹爪目标取决于手套或按钮，与右 Grip 分开。现场值必须重新标定。
- 头显中旧 0.3 APK 没有这条 ROS 链路。保存场景的 **Ros Host / Ros Port / Ros Mode** 后，使用 **Tools → Shenhao → Build Standalone PICO APK** 重建并安装。ROS 模式只读场景配置，不再复用旧安装器写入的网关地址和夹爪端点。本次未发布 APK。进入头显菜单后确认模式为 **ROS-TCP Sim**，看到实时反馈才使能，选择 **Return to scene** 后松开再按右 Grip。
- Unity 的水下模型相对接管时的显示姿态应用 J1–J4 实测变化量。面板五个数是反馈值。模型当前外观没有经过实机基座、工具中心点和零位的完整配准，不能用它判断距离障碍物还有多少毫米。

## 以前和现在如何求 J1–J5

| 阶段 | 手柄输入与逆解 | 发出的数据 |
|---|---|---|
| 原空间速度控制 | 跟踪空间中的相对平移，解析逆解 J1–J3，手腕滚转给 J4 | 关节目标减实测角，经死区和比例增益变为速度请求，走原 UDP |
| 上一版显控绝对角 | 复用同一组解析解和握持锚点 | Unity 把 J1–J5 目标发给显控网关，网关编码为 `ctl / 5 / 1`，经 WebSocket 回读 |
| 本次 ROS-TCP | 右 Grip 按下时冻结手柄局部坐标系，以上次解保持分支连续，重新握持用最新实测角 | Unity 发五个绝对目标，主机根据实际驱动把 J1–J3 拆成速度、J4–J5 拆成位置。可在仿真或预览模式叠加外力导纳修正 |

### 为什么选握持相对位姿

房间绝对映射要求手柄、头显定位原点、机械臂基座长期准确对齐。重定位或姿势改变容易改变目标。逐帧累加位移又容易把噪声累积起来。这里每一帧都和**本次握持的起点**比较，不累加前后帧位移。一直握住时，转腕不会把原有的平移方向带着转。若握住时手柄倾斜，沿房间竖直移动会同时投影到几个手柄局部轴上。希望上下直观时，在握持起点把手柄摆正。

在 [ShenhaoSpatialPose.cs](../../../Assets/Shenhao/Runtime/ShenhaoSpatialPose.cs) 中，令握持开始时的位置、旋转和实测关节为 `p₀, R₀, q₀`。

~~~text
d = inverse(R₀) · (p − p₀)                     手柄起始局部系
Rrel = inverse(R₀) · R                           相对旋转
p* = FK(q₀) + (d'.z, −d'.x, d'.y)               默认 Tracking Yaw 为零
J1..J3 = IK(投影到工作空间的 p*, 上一次连续解)
J4 = 起始 J4 + clamp(相对四元数绕局部 Z 轴的连续扭转角, ±40°)
J5 = 夹爪目标角，未控制时保持
~~~

`d'` 是去掉 3 mm 死区后缩放的位移，默认增益 0.065，先限制长度到 12 mm，再将局部左右和上下乘 2。如有偏航校准，随后旋转再换轴。手柄沿局部单轴走 53 mm，对应左右或上下约 6.5 mm、前后约 3.25 mm。投影、单次握持角限幅和控制器限速会进一步缩小实际动作。局部左右与上下的输入比例一致，接近伸直位置时实际可动空间不同。

模型腰高 0.128 m，两段臂长 0.414 m 和 0.2667 m，横向偏置 0.001 m。计算点为 `link4` 原点。前三轴的解析解枚举正负径向和两种肘型，在最多四组解中选角差平方和最小的一组。J1 单次握持默认最多偏移 4°，J2/J3 在竖直分量增大时上限逐渐增加至 8°。J4 保留滚转，J5 为夹爪电机角。此机构只有三个位置自由度和一个独立的腕部旋转自由度，无法同时独立跟踪手柄的 XYZ、俯仰、偏航和滚转。夹爪中心与 `link4` 有工具偏距时还需标定工具变换。

## ROS 数据合同与控制周期

~~~text
PICO / Unity  ─── ROS-TCP 10000 ───  Unity ROS-TCP-Endpoint
      ▲                                     │
      │     /shenhao/vr/<mode>/state         │ /shenhao/vr/<mode>/command
      └──────────────────  主机 ros_joint_servo.py
                           ▲             │
          实测 J1–J5、时间戳 │             ├─ J1–J3 速度
                           │             └─ J4、J5 位置
                        eRob 或 MuJoCo
~~~

| Unity 与主机间的话题 | ROS1 类型 | 内容 |
|---|---|---|
| `/shenhao/vr/<mode>/command` | `std_msgs/String` | 约 30 Hz 的 JSON。带正负号的 `target[5]` 单位为度，依次是 J1 到 J5。另带 `idle/drive/hold`、手臂和夹爪开关、会话和序号 |
| `/shenhao/vr/<mode>/state` | `std_msgs/String` | 约 50 Hz。实测 `joint_position`、受限目标 `unity_target`、反馈序号、已采纳指令序号和偏移 `offset_m`。被采纳不代表机械臂已经到位 |
| `/shenhao/vr/<mode>/wrench` | `geometry_msgs/WrenchStamped` | 仅启用实验导纳时使用。必须有递增时间戳、`base_link` 坐标系、外界作用于机器人的力，单位 N，当前只用三个力分量 |

| mode | 主机订阅反馈 | 主机发布前三轴速度 | 主机发布后两轴位置 |
|---|---|---|---|
| sim | `/shenhao_sim/erob_joint_state_real` | `/shenhao_sim/target_velocity` | `/shenhao_sim/target_position_order` |
| preview | `/erob_joint_state_real` | `/shenhao/preview/target_velocity` | `/shenhao/preview/target_position_order` |
| hardware | `/erob_joint_state_real` | `/target_velocity` | `/target_position_order` |

后三列都是 `sensor_msgs/JointState`。驱动用 `Joint1` 到 `Joint5` 命名。本机副本的 `position` 用度，`effort` 装的是电流读数，不能按标准关节力矩使用。主机按名字重排反馈。速度消息仅有前三个名字和 `velocity[3]`，位置消息仅有后两个名字和 `position[2]`。直接向 `/od_mp_order` 发五个角不符合这版 planner 的定义。单发五个位置给 `/target_position_order` 也驱动不了默认速度模式的前三轴。

[主机控制器](ros_joint_servo.py) 使用比例外环 `v = 4 × (q_limited − q_actual)`，再做速度、速度变化率和临近限位的制动限制，最后除以逐轴标定的速度增益。关节目标同时受范围、变化率和最大跟随误差约束。控制循环目标 100 Hz，Python 调度不提供硬实时保证。

Unity 先发 idle 取得会话，再发 drive，每个指令要回显主机最近 150 ms 内的真实反馈序号，重复、旧会话或其他输入源的帧会被拒绝。主机在传感数据超过 100 ms 或指令超过 200 ms 时撤销会话，向前三轴发送零速度，若仍有有效角度就向后两轴发保持角。Unity 接收超过 220 ms 没有新反馈、丢焦点或运动时丢跟踪会停止使能。重新握持会重取实测起点。TCP 接通、回显序号和软件停发都不能证明电机已经停止。

## 如何验证受力退让

普通跟随只用位置反馈。外力导纳额外计算一个小的位移偏移，再从名义目标姿态求关节修正。Unity 仍给出操作者的目标，外力反馈和导纳积分留在主机。

~~~text
M Δx'' + D Δx' + K Δx = Fext
Δq = V diag(σ / (σ² + λ²)) Uᵀ Δx，其中 J = U diag(σ) Vᵀ
~~~

本次原型取 M = 2 kg、D = 90 N·s/m、K = 1000 N/m，力死区 0.5 N，最大位移 6 mm、最大偏移速度 12 mm/s、关节修正向量最多 2°。雅可比最小奇异值减小时提高阻尼。输入超过 12 N、坐标系不符、力数据过期会撤销会话。这些是仿真参数，不能当作实机安全阈值。完全伸直时某些方向会失去瞬时运动能力，阻尼只能限制关节放大，不能补出自由度。

**最快复现**。Windows 在项目根目录运行下列命令。无需启动 ROS 或碰触实机。

~~~powershell
$py = 'D:\博科\Shenhao-PICO-Standalone-0.2\ControlHost\Python\python.exe'
& $py -B -X utf8 -c "import sys,unittest;sys.path.insert(0,'Sim/MuJoCo/Shenhao');unittest.main(module=None,argv=['test','test_ros_joint_servo','-v'])"
~~~

**在 ROS 仿真里看退让**。将终端三替换成 `python3 ros_joint_servo.py --mode sim --admittance`。在另一个已初始化 ROS 的终端运行以下测试源。先持续发送零力，按回车后只向仿真话题注入 3 秒侧向力，然后自动恢复零力。保持手柄静止并握住 Grip。按 Ctrl+C 停止力源会触发反馈中断，需重新使能。

~~~bash
python3 -c "
import rospy, threading, time
from geometry_msgs.msg import WrenchStamped
rospy.init_node('shenhao_sim_force')
pub = rospy.Publisher('/shenhao/vr/sim/wrench', WrenchStamped, queue_size=1)
window = [0.0]
def trigger():
    input('Hold Grip still and press Enter to apply +3.5 N for 3 s ')
    window[0] = time.monotonic() + 3.0
threading.Thread(target=trigger, daemon=True).start()
while not rospy.is_shutdown():
    m = WrenchStamped()
    m.header.stamp = rospy.Time.now()
    m.header.frame_id = 'base_link'
    m.wrench.force.y = 3.5 if time.monotonic() < window[0] else 0.0
    pub.publish(m)
    time.sleep(0.01)
"
~~~

## 实机接入前逐项核对

1. 对照现场 `erob_master_ros1/src/erob_canopen_ros1.cpp`。本机第 214–228 行设置混合模式，第 275–285 行注册话题，第 1015–1024 行生成反馈，第 1115–1177 行分发命令，第 1391–1396 行做速度换算。现场固件、减速比、极性、编码器零点及多圈处理需要逐轴核实。当前模型沿用 `planner/config/config.yaml` 的全正极性、零偏移。
2. 原驱动速度下发除以 60，读回乘以 360。仿真按这个关系使用倍率 6。实机需独立核实每个轴每单位原始速度命令对应多少度每秒，不能凭这两个常数推断实测速度。URDF 的限位记录全零，必须使用现场确认的角度边界。
3. 在主机准备 `limits.json`。以下模板中的 null 故意不能启动，须用已核实的数字替换。前四项各有五个值，最后一项只有前三轴。J2 下限不得小于 −105°，J5 范围限制在 0–400° 内，现场允许范围可能更窄。

~~~json
{
  "min_deg": [null, null, null, null, null],
  "max_deg": [null, null, null, null, null],
  "max_deg_s": [null, null, null, null, null],
  "max_follow_error_deg": [null, null, null, null, null],
  "velocity_deg_s_per_unit": [null, null, null]
}
~~~

4. 先在已有真实反馈的条件下运行 `python3 ros_joint_servo.py --mode preview --limits limits.json`，Unity 对应 **Preview**。预览只发布到 `/shenhao/preview/...`，不会向驱动话题写命令。逐轴对照手柄方向、实测角和目标。预览时实际关节不会跟着预览指令动，跟随误差限制生效是正常的。
5. 审查主机驱动的独立断令停车、每个电机 CAN 数据更新时间、速度上限、机械限位、急停以及工作区域。当前源代码定时重发缓存角度并写入新时间戳，ROS 消息新鲜不能证明每个电机的 CAN 数据新鲜。主机节点崩溃时无法保证送出零速度。没有验证独立停车能力前只使用 Sim 或 Preview。未实现环境碰撞检测。
6. 只有在现场确认上述条件后，才使用 **Hardware** 与 `python3 ros_joint_servo.py --mode hardware --limits limits.json`。该命令不负责给电机上电或清故障。用 `rostopic info /target_velocity` 和 `rostopic info /target_position_order` 核查控制源，不能同时运行原 planner、其他手柄控制器或柔顺启动组合。节点启动时检查已存在的发布者，运行中仍需确保独占。

**现有触觉链路先保留关闭。** 原 `tactile_gripper/scripts/tactile_gripper_ft_estimator` 输出 `/tactile_gripper/wrench_estimated`，默认坐标系 `tactile_gripper_left`。其 README 明确读数未做物理单位标定。原 `grasp_compliance_controller` 用 torque.z 修正 J4、用 total_z 调节 J5，默认收 `/target_position_order` 发 `/target_position`，但当前 eRob 源码却直接订阅 `/target_position_order`。直接一起启动可能绕开柔顺输出。应先校准受力方向、牛顿换算、零偏、工具重力和水下浮力，验证传感器覆盖哪些接触，再统一驱动订阅和控制来源。仅改变 frame_id 无法完成坐标变换。当前程序禁止在 hardware 中开启实验导纳。

## 论文与本项目的取舍

- [GHOST in the Robots，2026，预印本](https://arxiv.org/abs/2608.29080) 用握持起点建立相对控制关系。这里把相同思路用于四轴 arm5，并将手柄可控姿态限制为滚转。
- [J-PARSE，2025 首发，2026 修订，预印本](https://arxiv.org/abs/2505.00306) 依据可运动方向处理奇异区。当前采用解析主解加受力修正的自适应阻尼最小二乘。还没有实现论文完整的方向投影算法。若要减少接近伸直时的横向迟滞，可以对比方向投影与当前阻尼法。
- [Flacco 等，IEEE Transactions on Robotics，2015](https://www.diag.uniroma1.it/~labrob/pub/papers/TRO_SNS_Jun2015.pdf) 研究硬关节约束和任务缩放。前三轴控制 XYZ 几乎没有多余自由度，可以借鉴任务降速，下一步可用带关节边界、速度与加速度约束的二次规划联合求解。
- [Keemink 等，IJRR，2018](https://journals.sagepub.com/doi/10.1177/0278364918768950) 分析导纳、力滤波、内环带宽和稳定性的关系。先用固定参数、单向环境力退让，再基于接触测试调参。
- [Bilateral Teleoperation with Compliant 6-DOF Pose-and-Force Sensing，2026，预印本](https://arxiv.org/abs/2605.19255) 将传感、局部阻抗和跨网络遥操作分开。本文仅做从端三轴平移退让，PICO 手柄没有实现双向连续力反馈。论文的时延和稳定性结果不能套用到本机。

## 验证范围

- Unity 2022.3.15f1c1 编辑器离线检查包括斜握、局部换轴、正逆解、纯扭腕、扭转跨过 ±180°、姿态突跳和再次握持。Editor 与 Android 源码编译通过。
- [本机环回测试端点](ros_tcp_loopback_check.py) 只监听 127.0.0.1。运行它后，将打印的端口设为环境变量 `SHENHAO_TEST_PORT`，以 Unity 批处理执行 `-executeMethod Shenhao.ShenhaoRosPoseChecks.Loopback`。真实 Unity ROS-TCP Connector 发送合成输入，经过本机协议测试端点、主机控制算法和 MuJoCo，再订阅反馈。一次结果从 `[12, -25, 38, 17, 60]°` 到 `[11.857, -25.997, 36.254, 18.995, 60.000]°`，松手后退出跟随。批处理没有绕过运行时焦点保护。
- [控制算法测试](test_ros_joint_servo.py) 在 MuJoCo 中给出 `[14, -26.7, 39.6, 19, 75]°`，得到 `[13.9999, -26.7001, 39.6001, 19.0000, 75.0000]°`。合成 +3.5 N 的 Y 向输入导致约 +3.0014 mm 位移，撤力后的位移残差约 0.0023 mm。这是向控制器注入的模拟信号，未模拟真实接触材料、传感器延迟或水动力。
- 尚未在 Linux ROS master、官方 Endpoint 进程、实体 PICO 手柄、真机或真实力传感器上完成联调。实机性能以现场试验为准。
