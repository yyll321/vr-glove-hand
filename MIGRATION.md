# Windows 迁移与复现

工程入口为 `Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity`。先完成工程导入和软件回归，再佩戴 PICO 与 UdexReal 手套验收。研究脉络和聊天记录索引见 [研究演进与复现证据](Documentation/ResearchHistory/README.md)。

## 编辑器版本

旧机保存与验证的版本为 **2022.3.15f1c1 (18739dc7bca8)**。国际版 **2022.3.15f1** 可以在独立副本尝试导入，但两者的构建修订不同，国际版的 PICO、资源导入与 APK 路径尚未验收。用同版 **f1c1** 恢复原环境。现有国际版 Unity Hub 可以保留，单独将 f1c1 安装到另一目录，安装后在 Hub 的 `Installs → Locate` 选中对应 `Unity.exe`。Windows 也可直接调用该 EXE。

离线包的 `Installers/UnitySetup64.exe` 已核对安装器内部版本。Hub 无法定位旧版时可用旧机安装包。另一个来源是 [Unity CDN 上对应的 Windows 安装器](https://download.unity3d.com/download_unity/18739dc7bca8/Windows64EditorInstaller/UnitySetup64-2022.3.15f1c1.exe)，该地址来自旧机 Hub 日志。

## 迁移副本验证

旧机用 f1c1、空白 Library 和离线 PICO 插件首次导入，任务一 **74 项通过、0 失败**。无图形首次导入时 URP 的材质后处理出现两次 NullReferenceException，后续编译和任务一回归完成。研究网站本地构建及 18 项 API／数据断言通过。见[验证记录](Documentation/ResearchHistory/Evidence/migration-validation.json)。新机国际版、真实头显和手套、重新打包 APK 仍需分别验收。

## 取得工程

**GitHub**。装好 Git for Windows，登录能访问仓库的账号。在 PowerShell 执行：

```powershell
git lfs install
git clone --branch codex/windows-migration-20261123 https://github.com/yyll321/vr-glove-hand.git
Set-Location vr-glove-hand
git lfs pull
```

**离线**。如果用移动硬盘或局域网，同一目录下放解压后的 `Project` 和 `Offline`。解压项目源代码文件时保留 `.meta`。首次运行复现脚本会从 `Offline/PICO` 安装工程本地插件。URDF Importer `0.5.2-preview` 已嵌入 `Packages/com.unity.robotics.urdf-importer`，对应上游提交 `90f353e4352aae4df52fa2c05e49b804631d2a63`。Unity 注册表包在首次缺少本地缓存时需要联网，后续打开会复用本机缓存。

## 恢复插件及验收

从工程根目录运行，Windows PowerShell 或 PowerShell 7 均可。默认查找相邻的 `Offline` 文件夹以及 Hub 的常见安装位置。自定义的编辑器目录可用 `-UnityEditor 'D:\…\Editor\Unity.exe'`。

首次恢复完成后，可在 Unity Hub 添加此工程，用同一个编辑器直接打开并保存修改。PICO SDK 的本地安装和启动修复会保存在工程目录。Android SDK、NDK 和 OpenJDK 可使用对应编辑器的默认目录，或在 External Tools 指定已有的本地工具目录。Android 构建需要用纯英文路径打开工程。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Tools\Initialize-Reproduction.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\Tools\Initialize-Reproduction.ps1 -RunRegression
```

若离线包放在其他位置，加 `-OfflineRoot 'D:\Unity-Migration\Offline'`。也可使用 `-FetchPackages` 从厂商地址拉取 PICO Integration SDK **3.4.0** 和 Live Preview **1.0.5**，下载结果会和归档的 SHA-256 核对。可在 `LocalPackages/` 查看还原结果，每个目录都有自己的 `package.json`。首次导入时 Unity 会重建 Library，脚本为自动回归预留 20 分钟。结果在 `Logs/TeleopAcceptance/migration/results.json`，编辑器日志在同目录。另见 [任务一验收](Documentation/TeleoperationLearning/TASK1_ACCEPTANCE.md)。

如要试用已装的国际版，先复制一个工程副本，在副本上加 `-UnityEditor '…\2022.3.15f1\Editor\Unity.exe' -AllowInternational -RunRegression`。测试导入和 Console，再分别验收头显实时预览和 Android 构建。不要在同一工作目录反复切换编辑器版本；比较结果时保留两个副本。

## 设备、APK 和附加工具

| 操作 | 做法 |
|---|---|
| Windows PC 预览 | Unity 保持 Windows Standalone，使用 DX11。通过 PDC 配套串流连接 PICO，打开 `UnderwaterRadarSurveyEditable.unity` 并 Play。已有 PDC 先复用。离线包附旧机 PDC 1.5.0、企业串流 2.2.0 安装包和原机串流服务安装器。串流服务要和 Live Preview 版本配套。 |
| 手套 | 用 `Offline/HandDriver/HandDriver.exe` 或厂商 Windows 独立版。连好并校准手套，启用 UDP 输出。本机 Unity 用 `127.0.0.1:5555`，PICO 独立 APK 时发送到头显当前局域网 IP 的 5555 端口。首次以张手、握拳逐根核对。 |
| 三轮实机验收 | 两区分别检查掌心轨迹、抓持、碰撞护卫、 haptic 脉冲与活动音频。打开 `Tools > Underwater > Task 1 > Wearer acceptance - 3 consecutive cycles`，记录「抓取—移动—释放—复位」。结果和软件回归单独记录。 |
| 重新打 APK | 为同一编辑器装 Android Build Support、SDK & NDK Tools、OpenJDK，确认 SDK 有 `android-32`。需要离线配置时，从 `Offline/AndroidTools` 取 `SDK`、`NDK`、`OpenJDK`，在 Unity Preferences → External Tools 指向这三个目录。打开主场景运行 `Tools > Underwater > Research > 42 Build Current Grasp Scene PICO APK`，该入口处理 URDF 的 Android 插件冲突。验证双目、后方双画面、UDP 和音频。见 [APK 清单与旧机结果](Documentation/PICO后方抓取双画面与APK.md)。 |
| 只想先跑旧成品 | `Offline/Demo` 保留旧机 Windows 成品目录和 PICO APK。它们是此前构建的产物，最新源码要在新机重新构建后对照。 |
| 实验脚本 | 安装 Miniconda 或 Python。旧机音频脚本先查环境变量 `UNDERWATER_PYTHON` 再找 Python。部分一次性截图、Office 汇报及 ROV 素材导入脚本含历史机器路径，分别按源文件更新。 |
| 重建／论文工具 | 在 Windows 观察 3DGS 时按 [重建说明](RECONSTRUCTION_TRAINING.md) 使用 DX12 或 Vulkan。真实视频训练需要另外准备数据和 CUDA 环境，已有合成样例和运行入口可用。Node.js 用于研究网站，Word/PowerPoint 用于附带的渲染脚本。 |

厂商入口：[Git for Windows](https://git-scm.com/install/windows) · [PICO 开发资源](https://developer.picoxr.com/resources/?platform=unity) · [PICO 串流说明](https://developer.picoxr.com/document/unity/download-streaming-service/) · [UdexReal HandDriver](https://udexreal.gitbook.io/udexreal-docs/software-instruction/software-instruction/download-and-installation) · [Unity Android 环境](https://docs.unity3d.com/2022.3/Documentation/Manual/android-sdksetup.html)。

## 在新电脑交给 Codex

在 Codex 打开该工程文件夹，粘贴以下任务。

> 请读取 MIGRATION.md、Documentation/ResearchHistory/README.md 和 CHAT_INDEX.md（在 ResearchHistory 目录内）。检查编辑器版本和相邻 Offline 目录，安装包由我在 Windows 上确认安装。帮我恢复依赖，运行 Initialize-Reproduction.ps1 的软件回归并检查 Unity 日志和场景。优先保持旧机 2022.3.15f1c1 验收基线。若只有国际版 f1，先用独立副本验证，保留基线。帮我验收 PICO Live Preview、UdexReal UDP 和 PICO APK 构建，真实佩戴操作由我执行。最后列出通过项、失败日志和仍需测量的指标。继续论文工作前，请保留已有事实和聊天、提交、验收证据之间的对应关系。
