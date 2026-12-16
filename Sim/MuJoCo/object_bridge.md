# WA100 手与物体运行时桥

## Unity 和 MuJoCo 共用一份物理状态

从工程根目录运行 `Tools/Start-Wa100HandDriverMuJoCo.ps1`。服务只使用本机 UDP 5560。在 `UnderwaterRadarSurveyEditable` 进入 Play，打开 **Tools → Underwater → WA100 → Glove Anchor Mapping**。

1. 选择带「当前操作区」标记的 WA100，点「启用已选标定并校零」。自然张开手，等校零提示消失并出现角色号。
2. 对照面板里的对掌和屈伸两行，分别做只移动拇指根和只弯拇指指节的动作。
3. 点「同步当前区的 WA100 与物体」。Unity 收到第一帧后切换到纯显示关节和物体。MuJoCo 查看窗口读取服务里的同一个模型和状态。
4. 「结束 MuJoCo 同步」恢复该区本次 Play 开始同步前的物体模式。也可退出 Play。

手套原始角度仍由 Unity 的既有接收器在 5555 接收。Unity 用当前标定的同一映射发送六路期望弧度和腕姿，MuJoCo 以 1 ms 求解 11 轴与物体，50 Hz 回传同一步的实际关节角、掌座、物体位姿和指尖力。Unity 手模型按回传状态显示，拇指对掌和远节依照 U1 换符号，Pitch 保持 0°。腕部仍由场景给定位姿，MuJoCo 负责手指和任务物体间的接触。场景动物按原 BoxCollider 代理建模。

状态同时记录手套报文进 Unity、Unity 发命令、MuJoCo 发状态和 Unity 应用的时间。这里的延迟从 HandDriver 报文到达 Unity 开始计量。手套超过 200 ms 未更新时，MuJoCo 保持手指姿态。Unity 超过 200 ms 未收到后端回包时固定手和物体的最后显示状态。

单独排查手套时，可显式用 `-Replay` 回放，或退出 Unity Play 后用 `-StandaloneLive` 临时占用手套口。

## 连续指垫映射预览

Windows 下直接双击 [Start-Wa100Continuous.cmd](../../Tools/Start-Wa100Continuous.cmd)，或在工程根目录运行以下命令。这个入口直接调用 Python，适用于 PowerShell 提示「此系统上禁止运行脚本」的情况。已默认启用连续映射。

```powershell
.\Tools\Start-Wa100Continuous.cmd
```

看到 `WA100 scene service listening on 127.0.0.1:5560` 后保持窗口开启。MuJoCo 画面在 Unity 开始同步后出现。用完在命令窗口按 Ctrl+C 停止。若只需在 Unity 看画面，可以加 `--no-viewer`。

已能运行 PowerShell 脚本的环境也可用 `Tools/Start-Wa100HandDriverMuJoCo.ps1 -ContinuousRetarget`。两个入口只需启动一个。它们都优先读取最新有效的右手 `profile-opposition-range.json`，其次选 `profile.json`。手动指定已有标定时，CMD 入口用 `--retarget-profile`，PowerShell 脚本用 `-Profile`。

1. 在 Unity 进 Play，打开 **Tools → Underwater → WA100 → Glove Anchor Mapping**。勾选「试用连续指垫映射（MuJoCo）」，再点「同步当前区的 WA100 与物体」。
2. 张开并放松右手，等约 3 秒校零。面板会显示实际驱动来源、捏合进度、指垫与末节网格间隙，并列出六轴目标角和显示角。
3. 「结束 MuJoCo 同步」后可取消勾选，恢复原映射入口。

HandDriver 继续把一帧手套角度发到 Unity 的 5555。Unity 把同一手套角色的原始角度转给 5560，并在预览期间暂停场景手的 Unity 映射。MuJoCo 用已有标定估计对掌、屈伸与闭合，按拇指与食指的共同运动连续调整三个主动轴。指垫与末节 CAD 间隙参与限制，接触力由现有 MuJoCo 模型求出。该预览输出连续的捏合进度和物理间隙。

连续映射使用 CAD 掌壳上的 `Thumb_J1` 安装点 `(31.00, -13.40, 53.25) mm`（缩放前）。MuJoCo 回传同帧拇指根部位置，Unity 的显示手跟随这个位置。池区与海底的旧挂载都比该安装点沿手轴偏向手腕约 12.47 mm，横向向掌外偏约 4.69 mm。

### 空手指尖捏合与拇指独立控制

空手捏合用上面的默认连续映射命令。手套沿用 HandDriver 的 Unity UDP 输出，发往 `127.0.0.1:5555`。本机现有标定的右手角色为 `35`。更换手套时指定与当前角色匹配的右手标定。个人标定是本机校正层，后端仍需要已有的六轴标定。

在 **Glove Anchor Mapping** 勾选「试用连续指垫映射（MuJoCo）」，选择当前操作区。同步前即可切到「个人标定」记录。按钮直接检查 UDP 5555，缺少新帧时显示原因，不要求 5560 回包。请在同步开始后另外放松张手约 3 秒，完成本次佩戴校零。

| 模式 | 操作与用途 |
| --- | --- |
| 自由控制 | 关闭捏合引导。先张开四指，依次只对掌、只弯拇指、同时做这两个动作。看目标角的对掌与屈伸能否单独改变，食指是否误弯。完成个人拇指标定后，这里也会沿用两轴校正。 |
| 自动辅助 | 默认模式。从拇食共同运动估计靠近程度，扣除标定中单独弯拇指和复合拇指动作引起的食指串扰。接近本机 `r3` 约 −35° 的读数下限时，结合 `r20` 的剩余行程、张手零位和食指增量。持续部分松开也能退出末段引导。 |
| 实戴辅助 | 读取本机独立采集的多次示范，按与悬停、轻触、其他动作的距离连续引导。只适用于空手捏合。窗口会提示是否已加载同角色参数。 |
| 本次三步 | 每次戴好后依次记录张手、拇食指尖相距约 1 cm、轻触。分别估计拇指和食指沿本次示范靠近的进度。只用于空手捏合，保持固定腕角。更换角色、推流中断 2 秒后再连接、退出 Play 或重新标定都会清除这组三步。 |
| 个人标定 | 保持相同腕角，右手每步停稳约 1 秒，用另一只手点「记录」。按顺序做张手、充分对掌、只弯拇指、对掌加弯曲，再做两轮约 1 cm 悬停与轻触。每次都先松开再重复。提示不稳定或样本重叠时重录这一步。重新佩戴、换腕角后效果变差时点「重新标定」。 |

前四步用 `r0、r1、r2、r3、r20` 拟合对掌和屈伸两轴的双线性曲面。两轴难以分开时回退到原标定。若最后几步总是无法区分，可切到自由控制使用本次前四步有效的结果。后四步加入食指 `r5、r6、r7`，用同一人两次悬停和轻触的距离估计引导量。

八步全部成功后自动写入 `Application.persistentDataPath/GlovePinch/right-<角色哈希>.bin`。本项目在 Windows 默认位于 `%USERPROFILE%\AppData\LocalLow\DefaultCompany\My project\GlovePinch`。同项目同账号下，Sample 启用右手校正和 WA100 连续映射会在首个完整角色帧时读取同一份标定。每次进入 Play 仍需选择对应模式。自动辅助沿用原算法。重新标定时旧文件留到八步全部成功才替换，中途退出可在下次 Play 恢复旧文件。同一角色换人、戴法变化、设备重新校准后要复核。不会写回厂商程序。

自由控制中，拇指伸直且充分对掌时记录拇指根的 `r2、r20` 相对值。弯曲时按剩余根部行程补偿对掌衰减。根部回撤、切换模式或断流后清除参考。食指仍由手套控制，只有用户将三轴送入指尖目标附近时才允许末节接触。

### 独立采集

退出 Unity Play，保持 HandDriver 向 5555 推流，双击 [Test-Wa100GloveLive.cmd](../../Tools/Test-Wa100GloveLive.cmd)。每步 5 秒，平腕和略抬腕各三轮。只保存同一发送端同一角色的完整右手包，按窗口轮询降采样。数据在 `Logs/MuJoCo/ObjectBridge/GlovePrecision/Live/<时间戳>/`。关闭窗口会中止，未完成的轮次不作通过判定。

完成后脚本释放 5555，按收到的时间间隔在记录过的 Flange626 虚拟腕姿上回放各个模式。物理计算需要时间，请等命令窗口完成。返回码 0 表示所有模式均通过，2 表示至少一种模式未达到工程门槛。可用 `Tools\Test-Wa100GloveLive.cmd --replay "完整采集目录"` 复算，使用运行时最新有效的右手基础标定。报告中的距离为场景毫米，角度为模拟实际关节角。腕姿和动作来自提示，未经相机或触点确认。

使用多轮示范时执行 `Tools\Test-Wa100GloveLive.cmd --fit "完整采集目录"`。本机只保存一份 `Logs/MuJoCo/ObjectBridge/GlovePrecision/working-guide.json`，重新拟合会替换。该文件按照角色校验，独立于 Unity 八步标定。重启 [Start-Wa100Continuous.cmd](../../Tools/Start-Wa100Continuous.cmd) 后在同步面板选择「实戴辅助」。加载后验收脚本也会增加第三组回放。原始数据和个人参数均留在本地。

固定参数后执行 `Tools\Test-Wa100GloveLive.cmd --short`，两种腕姿各一轮，共 90 秒。复算这类目录要同时指定 `--short --replay "短测目录"`。首次结果为 `report.json`，复算写 `replay.json`。训练目录的回放不能作为独立验收。

仅测捏合可用 `Tools\Test-Wa100GloveLive.cmd --pinch-only`。保持平腕，先张手校零，再按提示重复三轮悬停、轻触、张开。每步 5 秒。拇指屈伸读数超出示范范围时，「实戴辅助」需要先稳定悬停约 0.35 秒，随后按拇指根的相对移动控制最后一段闭合。无法用这种方式测出实际接触力。

空手模式下对掌目标上限约 89.95°。两个拇指屈伸关节按 1:1 耦合，每节目标限为 55°，给掌壳留出空间。末段三轴伺服目标平滑趋向 `[80.5°, 34.5°, 60.6°]`。由 MuJoCo 对拇食末节凸包单独求解接触，当前约 2.592 倍场景缩放下接触边距约 0.8 mm。其余三指保留各自目标。试件模式继续使用 `[86°, 28.5°, 58°]` 以及原有间隙限制。

观察「虚拟拇食末节」和「网格间隙」判断模型是否合拢。指垫碰撞代理用于物体接触，位置与 CAD 指尖不同。空手末节贴近时，指垫代理仍可能相隔约 13 mm。捏合百分比、虚拟接触都不能证明真人两指已经碰到。若需要可靠的真实接触开关，可在手套拇食指腹加一对接触片或薄膜压力传感器，单独同步触碰时刻，角度继续控制靠近和松开。

### 检查 HandDriver 的人手预览

单独打开 `Assets/HandDriver/Scenes/Sample.unity` 进入 Play，打开同一个 **Glove Anchor Mapping** 窗口，点「本次三步校正」或「启用右手校正（八步）」。此时只需 HandDriver 向 Unity 推流。核对窗口显示的首个完整右手角色，然后按上表录三步或八步。若角色不对，停掉其他角色的推流，点「重新标定」。预览从同一帧读取 24 个角度。按个人引导量，在保留骨长的条件下限制拇食指节和指根的额外旋转，让两个指尖节点靠近。可直接对比校正前后指尖骨骼间距，或点「恢复原预览」。骨骼间距与皮肤网格的实际间隙可能不同。外部 `HandDriver.exe` 的画面和 UDP 内容保持原样。

### Unity 实戴捏合验收

1. 重新戴好右手套，固定腕角。若同样姿势的输出已变，先做 HandDriver 自带动作标定。向 `127.0.0.1:5555` 推流。启动一次 `Tools\Start-Wa100Continuous.cmd`，等待监听端口 5560。
2. 保存当前场景。Unity 菜单 **Tools → Underwater → WA100 → Session Pinch Review** 进入水下测试场景。请勿同时开其他同步或独占 5555 的采集器。张手，等窗口出现 `tracking` 和手部特写。若未出现，检查下方的回包错误提示和后端角色。
3. 选择「慢速验收」每步 7 秒，共 91 秒，或「常速验收」每步 5 秒，共 65 秒。按大字做动作，小字只预告下一步。前三步标定本次佩戴，随后参数固定。保持真实动作，避免看着模型反复调整手指。标定不稳定或数据重叠时窗口会重复当前步骤。单指变化量偏小会在验收结束后提示。
4. 在 `Logs/MuJoCo/ObjectBridge/GlovePrecision/UnityPlay/<时间戳>/` 查看 `glove.csv`、`display.csv` 和 9 张场景特写。按源时间戳对齐两份记录，不能按行号配对。退出 Play 后在工程根目录执行 `python Sim/MuJoCo/verify_glove_session.py "本次目录"`，生成 `unity-report.json`。全部通过时退出码为 0，未达标为 2。

每次提示的最后 0.75 秒用于评分。悬停要求末节间隙中位数至少 6 mm，张手至少 20 mm，均无模拟接触。轻触要求间隙中位数大于 0 且小于 1.5 mm，模拟接触帧至少 80%。另检查新帧覆盖和显示关节误差。报告把悬停全程出现的接触单列在 `hover_with_transient_contact`，工程验收也要检查这一项及实际悬停间距。间距达到 6 mm 的分离要求并不保证能复现 10 mm。模拟接触来自 MuJoCo 末节碰撞体。真人接触时刻、压力和关节真值仍需独立测量。

## 拇食试捏

如需夹持青色试件，先停止空手映射服务，改用 `.\Tools\Start-Wa100Continuous.cmd --pinch-trial`。对应的 PowerShell 脚本命令如下。

```powershell
.\Tools\Start-Wa100HandDriverMuJoCo.ps1 -ContinuousRetarget -PinchTrial
```

在 Play 的 **Glove Anchor Mapping** 窗口勾选「试用连续指垫映射（MuJoCo）」，点「同步当前区的 WA100 与物体」。先自然张开右手等校零。MuJoCo 根据同步时的腕姿把一枚青色试件放在拇食下方。腕部往下靠近约 25 mm，拇指和食指捏住试件中间收窄处，两路接触力出现后慢慢抬腕。MuJoCo 与 Unity 面板都会显示拇指力、食指力和抬升高度。结束并重新同步可以把试件放回新同步姿态下的支座。

参考场景的试件质量为 6 g，夹持处约 46 mm 宽，外形约 70 × 32 × 31 mm。MuJoCo 用接触和重力求解其自由位姿。试件肩部和支座帮助重复摆放及夹取，抬起后可滑移或掉落。试捏时禁用原场景物体与指垫间的碰撞。Unity 用回传位姿绘制试件，支座见 MuJoCo 窗口。正常预览启动时去掉 `-PinchTrial` 即可。

## 旧版物体模式

从工程根目录启动本机 MuJoCo 物体服务。

```powershell
$env:PYTHONPATH = (Resolve-Path -LiteralPath 'Logs/MuJoCo/u1-runtime').Path
& 'D:/软件/Miniconda3/python.exe' -B Sim/MuJoCo/object_bridge.py
```

打开 `UnderwaterRadarSurveyEditable`，选中一个海星或鱿鱼，在 `UnderwaterGraspTarget` 的 **Drive Mode** 切换为 **MuJoCo**，再进入 Play。两区均已接入。所有目标的默认值为 **Attach**。保留 Attach 的目标继续使用原有抓取条件、挂载和释放流程。

服务绑定本机 UDP `127.0.0.1:5560`。Unity 使用同一个客户端 socket 发送状态并接收回包。目标由当前活动区域决定，只有选为 MuJoCo 的物体进入这次会话。手套继续使用原端口与既有映射。

### 数据

- Unity 按 50 Hz 读取六个实际 `ArticulationBody.jointPosition` 坐标。顺序为拇指对掌、拇指屈伸、食指、中指、无名指、小指。对掌取负，角度单位为弧度。报文同时保留实际腕位姿和 `base_link` 位姿。`palm_flange_position_m` 将掌壳已有的局部安装法兰偏置（横向 −4.8 mm、沿手轴 +62.6 mm）转到 Unity 世界坐标，作为 MuJoCo 掌座原点。
- `thumb_mount_offset_m` 记录拇指根相对法兰的位置，使用已换算为场景米的掌座局部坐标。旧映射和旧物体模式在建立会话时使用这个坐标。连续映射使用 CAD 安装点。
- 报文位姿为 Unity 世界坐标，位置用米，四元数按 `x/y/z/w` 命名。服务把它转换为 MuJoCo 坐标。按场景掌座的平均缩放调整碰撞代理，五个耦合轴沿用模型的 1:1 关系。场景手套驱动始终留在 Unity。
- MuJoCo 以 1 ms 步进返回每个物体的位姿和五路法向力。按物体判断持有状态时，拇指和至少一根其他手指的法向力分别需达到 0.1 N。物体保持原场景父节点，Unity 刚体为 kinematic，局部碰撞关闭。
- 停止收到有效回包 200 ms 后，Unity 保持最后物体位姿，报告一次断流。日志分别记录 `mujoco_sim_time_s`、`unity_rx_utc_us` 和同机的 `sender_to_unity_rx_ms`。

本轮使用现有目标的 BoxCollider 尺寸与刚体质量建自由体，支撑平面取初始目标底部高度，接触沿用 U3 指垫。海星和鱿鱼在这里是刚性碰撞代理。持有标记反映指尖接触，提升高度和滑动由物体动力学决定。

### 旧版验收

主场景 Play 使用隔离的 HandDriver 回放输入。池区与海底各通过 18 项检查，出方向实测 50.08 Hz 与 50.94 Hz。回包驱动目标分别下落 0.2581 m、0.2365 m，并转动 28.461°、25.953°。杀掉独立 MuJoCo 进程后，两个区域的物体都在半空无可测位移或转角，Unity 只报告一次断流，回放手套仍能改变关节实测角。

新服务另用 U3b 的六轴实回读和掌座轨迹重放了 35 mm ABS。确认对指接触带起方块，最高 31.05 mm，连续 0.78 s 高于初始位置 5 mm 且有对指接触，随后滑落。该轨迹无法维持 120 mm 抬升，实际手套对场景动物的抓取尚未验证。

默认 Attach 的遥操作回归通过 74 项。额外的 UnderwaterRigChecks 在原版和新版均通过 33 项，两区各有一项相同的腕位置收敛失败。

本地报告在 `Logs/MuJoCo/ObjectBridge`。原 Attach 回归位于 `Logs/TeleopAcceptance/mujoco-object-attach/results.json`。
