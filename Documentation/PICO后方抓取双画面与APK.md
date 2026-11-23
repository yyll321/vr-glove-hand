# PICO 后方抓取双画面与 APK

场景：`Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity`。

面板左侧显示原可切换视角（抓取 / 整臂 / ROV 正面），右侧常驻显示 WA100 后方抓取视角。水池、海底各有一台独立后方摄像头，随对应手腕移动；切区时自动使用该区画面。新增摄像头位于场景的 `Underwater_TaskConsole` 下，名为 `Pool Camera - WA100 rear grasp` / `Sea Camera - WA100 rear grasp`。

面板宽度维持 0.47 m，Y + 左 Grip 的隐藏/显示不变。两画面各 320 × 240，按原 cameraHz（默认 8 Hz）同时更新，使用独立 RenderTexture，避免相互覆盖。两台监控摄像头禁用自动逐帧渲染和 XR 双目，仅主头显摄像头使用双目。面板隐藏后不再更新监控画面。双路渲染仍有额外 GPU/CPU 成本，未据此宣称头显帧率不变。

后方视角以手掌到四指的方向确定前后，在其反方向后移 0.48 m、抬高 0.26 m、侧偏 0.16 m，观察指尖前方。偏移存为手腕相对向量，避免用户转头时观察点漂移。可在 `UnderwaterTaskConsole` 的 `rearDistance`、`rearHeight`、`rearSide` 调整，重新进入 Play 生效。

编辑器菜单：

- `40 Add Rear WA100 Grasp Cameras`：仅添加/配置两台后方摄像头与双画面，不重建机械臂、手指或沙层；保存场景前备份。
- `41 Verify Simultaneous Rear Camera Panel`：不启动 Live Preview，验证两区三个原视角与后方画面、独立纹理和跟随；结果在 `Logs/RearCamera/results.json`。
- `42 Build Current Grasp Scene PICO APK`：只打包当前抓取场景，输出 `Builds/PICO/UnderwaterGrasp-PICO.apk`。构建状态和报告位于 `Logs/AndroidApk`。

本轮编辑器渲染检查 17 项通过，0 错误；已检查实际截图，后方能看见 WA100 手背、指节和下方抓取区域。截图位于 `Logs/RearCamera`。未完成头显上的安装与实际帧率验收。

2026-10-28 21:31 构建成功，0 错误、2 条警告，耗时约 191 秒。成品 `Builds/PICO/UnderwaterGrasp-PICO.apk` 实际文件为 78,027,381 字节（约 78 MB）；Unity 的 `totalSize` 还计入其他构建输出，不能用作 APK 文件大小。`aapt dump badging` 已确认包名、最低 API 29、目标 API 32、`arm64-v8a` 与 INTERNET 权限，`apksigner verify --verbose` 确认 v2 签名有效。

APK SHA256：`6F473A05BA5DADC57F905FC420984C47E82ECB7FA22846EE2CBBCF421EBAE439`。

APK 配置：Android ARM64、IL2CPP、OpenGL ES 3、最小 API 29、目标 API 32、PICO 原生 XR Loader。包名 `com.boke.underwatergrasp`。强制 INTERNET 权限以接收手套 UDP；为反射创建的网络和 JSON 类型添加 `Assets/Runtime/link.xml` 防止 IL2CPP 裁剪。

构建兼容处理：URDF Importer 0.5.2 的桌面 Assimp 原生库被其旧版插件元数据误标为可用于 Android，首次构建发生 x86/x64 同名 DLL 冲突。APK 构建入口只在本次打包期间通过 `PluginImporter.SetIncludeInBuildDelegate` 排除该包的 `AssimpNet/Native` 桌面二进制，结束后清除过滤；不修改包缓存，也不影响已经导入的机器人网格和编辑器导入功能。该 APK 使用场景中已保存的模型，不提供 Android 运行时 URDF 网格导入。

APK 是头显独立运行，区别于电脑 Unity Play + Live Preview。电脑 HandDriver 原来发往 `127.0.0.1:5555` 的数据只能到电脑本机：要在独立 APK 里使用手套，需让发送端/UDP 转发链路发往 **头显的局域网 IP，端口 5555**，并保证设备互通。没有改动用户现有电脑端链路，也没有把电脑回环地址误认为头显地址。独立 APK 中手柄与显示走 PICO 原生接口。

安装后验收：先确认双目与转头正常；两区面板都应同时显示原视角和后方视角；按 Y + 左 Grip 隐藏/显示；移动机械臂时后方视角跟随手腕；再连接手套 UDP，检查握拳和松手、沙层/硬承托及震动。Android 平台切换会让编辑器重导入资源，回到桌面 Live Preview 可在 Build Settings 切回 Windows。
