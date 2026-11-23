# 旧机软件盘点与迁移需求

对话 ID `01a1f3a4-3d06-7233-ba7d-35c96f801542`。时间按北京时间（UTC+8）。

## 第 1 轮 · 2026-11-19 19:49

**用户**

这个项目我想转移到新的电脑中去，请你帮我搜索一下我需要在新的电脑里下载哪些应用

**当时答复**

按新电脑也是 **Windows** 来整理。如果你要继续编辑这个项目，先装 **Unity Hub、Unity Editor `2022.3.15f1c1`、Git for Windows**，再从旧电脑拷走两个 PICO 插件。项目目前通过旧电脑的 `F:` 盘路径加载这两个插件。

### 新电脑要下载什么

| 用途 | 应用和下载入口 |
|---|---|
| 打开项目 | **Unity Hub** 和 **Unity Editor `2022.3.15f1c1`**，版本号要带 `c1`。装好 Hub 后，可以按 `Win + R` 输入 `unityhub://2022.3.15f1c1/18739dc7bca8` 尝试安装。编辑器直链来自旧机 Hub 日志，当前下载可用性未能确认。[Unity Hub 官方安装页](https://docs.unity.com/en-us/hub/install-hub-win-mac) · [对应版本 Windows 安装包](https://download.unity3d.com/download_unity/18739dc7bca8/Windows64EditorInstaller/UnitySetup64-2022.3.15f1c1.exe) |
| 恢复 Unity 依赖 | **Git for Windows**。Unity 会通过 Git 拉取项目锁定的 URDF Importer `v0.5.2`。如果从 GitHub 克隆工程，也要启用 **Git LFS** 来拉取模型、贴图等资源。[Git 下载](https://git-scm.com/install/windows) · [Git LFS](https://git-lfs.com/) |
| 打包 PICO APK | 在 Unity Hub 给对应编辑器添加 **Android Build Support**，同时勾选 **Android SDK & NDK Tools** 和 **OpenJDK**。项目当前的目标 API 是 **32**，可核对 SDK 中是否有 `android-32`。[Unity 2022.3 Android 环境说明](https://docs.unity3d.com/2022.3/Documentation/Manual/android-sdksetup.html) |
| 用 PICO 头显实时预览 | 安装 **PICO Developer Center** 和配套串流服务。旧机装的是 **PDC 1.5.0**。如果你平时也用企业串流，旧机装的是 **PICO Business Streaming 2.2.0**。保留旧机验证过的串流和插件搭配，PICO 官方对两者有版本兼容要求。[PICO 开发资源](https://developer.picoxr.com/resources/?platform=unity) · [PDC 版本说明](https://developer.picoxr.com/document/updates-unreal/pdc-release-notes/) · [企业串流](https://business.picoxr.com/ch/doc/43j3qcoq) |
| 接 UdexReal 数据手套 | 安装 **UDEXREAL HandDriver Windows 独立版**。旧机已找到 `[旧机本地路径]`，可以备份整个目录。同机运行时，Unity 接收地址是 `127.0.0.1:5555`。[厂商下载页](https://udexreal.gitbook.io/udexreal-docs/software-instruction/software-instruction/download-and-installation) |
| 编辑和调试 C# | 可选装 **Visual Studio Community**，在安装器中勾选 **使用 Unity 的游戏开发**。[Visual Studio 下载](https://visualstudio.microsoft.com/zh-hans/vs/community/) · [Microsoft 配置指南](https://learn.microsoft.com/en-us/visualstudio/gamedev/unity/get-started/getting-started-with-visual-studio-tools-for-unity?pivots=windows) |

### 旧电脑要拷什么

1. **拷当前工程目录里的 `Assets`、`Packages`、`ProjectSettings`**，保留所有 `.meta` 文件。`Tools`、`Documentation` 和已有的 `Builds` 按需带走。当前工程有未提交和未跟踪的文件，直接复制本地文件才能带上这些改动。`Library`、`Temp`、`obj` 和 `.vs` 可以跳过。
2. **拷这两个已确认存在的 PICO 插件目录**。建议放到新工程根目录的 `LocalPackages` 下，在首次打开前，把 [Packages/manifest.json](../../../Packages/manifest.json) 中对应的 `file:F:/...` 改成 `file:../LocalPackages/目录名`。这样工程换盘符也能找到插件。[Unity 本地包路径说明](https://docs.unity3d.com/2022.3/Documentation/Manual/upm-localpath.html)

   | 插件 | 旧电脑目录 |
   |---|---|
   | **PICO Unity Integration SDK 3.4.0** · [官方发布页](https://github.com/Pico-Developer/PICO-Unity-Integration-SDK/releases/tag/release_3.4.0) | `[旧机本地路径]` |
   | **PICO Unity Live Preview Plugin 1.0.5** | `[旧机本地路径]` |

## 第 2 轮 · 2026-11-19 19:57

**用户**

就是需要哪些exe软件，比如pico develop centre等

**当时答复**

如果新电脑要继续跑 **Unity + PICO 头显 + 数据手套**，主要装这 **5 个 Windows 软件**：

| 软件 | 安装包或程序名 |
|---|---|
| **Unity Hub** | [Unity Hub 官方下载说明](https://docs.unity.com/en-us/hub/install-hub-win-mac) |
| **Unity 编辑器 `2022.3.15f1c1`** | 通过 Unity Hub 安装，版本号要带 `c1`。 |
| **Git for Windows** | 旧机有 `Git-2.53.0-64-bit.exe`。[官方下载](https://git-scm.com/install/windows) |
| **PICO Developer Center** | 旧机有 `picodevelopercenter-v1.5.0-win32-x64.exe`。装好后，在 PDC 的下载中心安装**串流服务**，用于 Unity 实时预览。[PICO 官方说明](https://developer-cn.picoxr.com/document/unity/download-streaming-service/) |
| **UDEXREAL HandDriver** | 接数据手套用。旧机程序在 `[旧机本地路径]`，迁移时带上整个目录。[厂商下载](https://udexreal.gitbook.io/udexreal-docs/software-instruction/software-instruction/download-and-installation) |

旧机的 **PDC、Git 和企业串流安装包**都在 `F:\Browser Download`。如果你平时用 **PICO 企业串流**，再带上 `BusinessStreaming-v2.2.0-cn (1).exe`。如果还要打 **PICO APK**，在 Unity Hub 给编辑器勾选 **Android Build Support、SDK & NDK Tools、OpenJDK**。

## 第 3 轮 · 2026-11-19 21:42

**用户**

但凡有用到或者需要用到的exe，列一个清单

**当时答复**

这份清单按 **Windows 新电脑**整理。我核对了工程脚本、旧机安装包和现有构建。**旧机 `F:\Browser Download` 里的 `UnitySetup64.exe` 已确认就是 `2022.3.15f1c1`**，可以直接带走。

### 安装或从旧电脑带走

| 用途 | 软件 / EXE | 什么时候需要 |
|---|---|---|
| 打开工程 | **Unity Hub** → `Unity Hub.exe` | 管理编辑器和构建模块。[下载](https://docs.unity.com/en-us/hub/install-hub-win-mac) |
| 打开工程 | **Unity Editor `2022.3.15f1c1`** → `UnitySetup64.exe` | 用旧机已确认的安装包，安装后运行 `Unity.exe`。 |
| 恢复依赖 | **Git for Windows** → `Git-2.53.0-64-bit.exe`，包含 `git.exe` 和 Git LFS | Unity 会用 Git 拉取 URDF Importer。从 GitHub 克隆工程时，Git LFS 用于取回模型和贴图。[下载](https://git-scm.com/install/windows) |
| PICO 实机调试 | **PICO Developer Center 1.5.0** → `picodevelopercenter-v1.5.0-win32-x64.exe` | 连接头显、装 APK、调试。[PICO 下载页](https://developer.picoxr.com/resources/?platform=unity) |
| PICO 实时预览 | **PICO Streaming Service** → `StreamingServiceSetup.exe`，运行时有 `ps_server.exe` | 从 PDC 下载中心安装与 Live Preview 插件配套的版本。[安装说明](https://developer-cn.picoxr.com/document/unity/download-streaming-service/) |
| PICO 企业串流 | **PICO Business Streaming 2.2.0** → `BusinessStreaming-v2.2.0-cn (1).exe` | 使用企业串流时安装。旧机也装了 **Steam** `steam.exe` 和 **SteamVR** `vrmonitor.exe`，走 SteamVR 串流时才需要。[企业串流](https://business.picoxr.com/ch/doc/43j3qcoq) · [SteamVR](https://store.steampowered.com/app/250820/SteamVR/) |
| 接数据手套 | **UDEXREAL HandDriver** → `HandDriver.exe` | 旧机在 `[旧机本地路径]`，整目录带走。接收器识别不到时再用同目录的 **`CH341SER.EXE`**。[厂商下载](https://udexreal.gitbook.io/udexreal-docs/software-instruction/software-instruction/download-and-installation) |
| 项目脚本 | **Miniconda / Python** → `Miniconda3-latest-Windows-x86_64.exe`、`python.exe` | 音频切换、诊断、截图和数据处理会用到。旧机脚本指向 Miniconda 里的 Python 3.13.2，换盘后要更新脚本路径。[Miniconda 安装](https://www.anaconda.com/docs/getting-started/miniconda/install) |
| C# 开发 | **Visual Studio Community** → `devenv.exe` | 旧机装了 2022。要编辑和调试 C#，勾选「使用 Unity 的游戏开发」。[安装说明](https://learn.microsoft.com/en-us/visualstudio/gamedev/unity/get-started/getting-started-with-visual-studio-tools-for-unity?pivots=windows) |
| 汇报导出 | **Word** → `WINWORD.EXE`，**PowerPoint** → `POWERPNT.EXE` | 工程里的 Word 和 PPT 渲染脚本会调用桌面版 Office。[Office 安装](https://support.microsoft.com/en-us/office/lifecycle/officeinstall/download-install-or-reinstall-microsoft-365-or-office-2024-on-a-pc-or-mac) |
| 研究网站 | **Node.js** → `node.exe`，**Microsoft Edge** → `msedge.exe` | `ResearchSites` 构建、测试用 Node.js，浏览器验收脚本调用 Edge。[Node.js 下载](https://nodejs.org/en/download) |
| 3DGS / NeRF 训练 | **WSL2** → `wsl.exe`，**NVIDIA CUDA Toolkit** → `nvcc`，另装 **Nerfstudio、FFmpeg、COLMAP** | 做离线训练才需要。FFmpeg 和 COLMAP 用于从原始视频或照片准备数据。旧机未检测到完整训练环境。[WSL 安装](https://learn.microsoft.com/zh-cn/windows/wsl/install) · [Nerfstudio 安装](https://docs.nerf.studio/quickstart/installation.html) · [FFmpeg](https://ffmpeg.org/download.html) · [COLMAP](https://colmap.github.io/install.html) |

### Unity 模块和附带的 EXE

- **打 PICO APK**：旧机安装包是 `UnitySetup-Android-Support-for-Editor-2022.3.15f1c1.exe`。在 Unity Hub 同时添加 **Android SDK & NDK Tools、OpenJDK**，核对 SDK 有 **API 32**。`adb.exe`、`aapt.exe`、`aapt2.exe`、`zipalign.exe` 和 `java.exe` 随工具链安装。[Unity Android 安装说明](https://docs.unity3d.com/2022.3/Documentation/Manual/android-sdksetup.html)
- **打 Windows IL2CPP 版**：旧机有 `UnitySetup-Windows-IL2CPP-Support-for-Editor-2022.3.15f1c1.exe`。这个构建目标也需要 Visual Studio 的 C++ 工具和 Windows SDK。[Unity 系统要求](https://docs.unity3d.com/cn/2022.3/Manual/system-requirements.html)
- **导出 WebGL**：旧机有 `UnitySetup-WebGL-Support-for-Editor-2022.3.15f1c1.exe`，要导出 Unity 网页版时再装。
- **脚本用到的辅助程序**：`powershell.exe`、`tasklist.exe` 随 Windows 提供。编译脚本用 Unity 自带的 `dotnet.exe`。PICO 串流服务目录里自带 `vc_redist.x64.exe`。

**已有成品也可以直接带走**：`UnderwaterBaseline.exe` 和 `UnderwaterResearch.exe` 已经在工程的 `Builds` 里，复制各自整个目录。`UnderwaterHydrodynamics.exe` 和 `UnderwaterRadarSurvey.exe` 有构建入口，需要时用 Unity 生成。

还有两份要一起拷的 Unity 插件目录：**PICO Integration SDK 3.4.0**、**PICO Live Preview 1.0.5**。工程目前用旧机 `F:` 盘的绝对路径引用它们，带走后要更新 `Packages/manifest.json`。

## 第 4 轮 · 2026-11-23 11:12

**用户**

现在新的电脑已经下载了unity hub国际版和unity2022.3.15f1（如果必须要unity2022.3.15f1c1才能打开这个项目的话，请告诉我），我想把这个项目迁移到新的电脑里面，同时里面已经下载了pico developer center，请帮我把需要用的一些软件安装包和插件等等一起上传到github（或者别的方便的形式），然后给我一个完全迁移到新电脑的方案，让我在新电脑打开codex就能直接实现全部复现这个项目，最好也整理这个项目的聊天记录，也上传至github，可以完全读取这个项目是如何一步步改进的，实现了哪些功能，做了哪些算法或者临场感改进措施等等，为之后的论文撰写提供支持
