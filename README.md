# gloves-hands

## 灵巧手工作台

双击 [启动工作台](Tools/Start-Wa100Monitor.cmd)，浏览器会打开本机页面。需要 Python、MuJoCo 3.3.7、NumPy 和 Pillow。首次启动会从项目模型和仿真记录生成 `Builds/Wa100Monitor/灵巧手工作台.html`。双击该文件可以离线回放、预览手型和导出记录。运行新的手势仿真或接收手套数据需要保留启动窗口。

- 拖动手模旋转视角，滚轮缩放。横向绘制手型曲线可同时修改六路目标角，点击「执行仿真」查看角度和电流。自碰撞时只回放接触前的片段。
- 点击「负载测试」切换中指空载、中指 10 牛、拇指 5 牛及两个位置增益工况。点击电流图定位动作，点击关节行单独查看一路。电流由仿真输出力矩幅值除以 0.35 牛米每安换算，六路相加不代表供电总线电流。
- 「手套跟随」使用已有的 `Logs/MuJoCo/GloveVision/glove-only.json` 和本机右手套数据。请先停止占用 `127.0.0.1:5555` 的其他接收端。跟随期间不使用摄像头，也不发送硬件指令。点击回看可保留最近 8 秒的连续动作并导出。
- 仅生成离线版可运行 `Tools\Start-Wa100Monitor.cmd --build`。数值回归检查见 [工作台测试](Sim/MuJoCo/verify_wa100_monitor.py)。

## 项目资料

任务一与学习入口：[WA100 遥操作学习与验收](Documentation/TeleoperationLearning/README.md)。包含当前问题、佩戴验收步骤、论文索引和逐步实验；软件测试与真实佩戴结果分别记录。

新电脑启动：[Windows 迁移与复现](MIGRATION.md) · [研究演进与聊天档案](Documentation/ResearchHistory/README.md)。
