# 3DGS 与 NeRF 重建场景

对话 ID `01a17196-462d-7c81-8f2d-902836c56575`。时间按北京时间（UTC+8）。

## 第 1 轮 · 2026-10-25 13:43

**用户**

新建一个scene实现NeRF和3DGS技术，我需要一个更快更高效的方式实现功能，做完了告诉我后续训练怎么做**路线一：3D Gaussian Splatting (3DGS) — 实时VR的首选**\
这是目前最契合你需求的方案。3DGS能从视频中快速重建出场景，并且渲染速度极快，能满足VR所需的**高帧率**（如75fps以上）和低延迟要求。

- **Unity集成已就绪**：开源项目 `aras-p/UnityGaussianSplatting` 允许你在Unity中直接加载和实时渲染通过3DGS训练的场景数据，实现高质量的新视角合成。还有研究专门探索了3DGS在VR头显中的直接部署或流式传输方案。
- **水下专用方案涌现**：针对水下光散射和颜色衰减导致的普通3DGS重建质量下降问题，学术界已提出 `AquaSplatting`、`WaterSplatting` 等专门方法，通过融合体积渲染来处理水下数据。`AtlantisGS`则致力于解决水下多视角数据稀疏的挑战。

**路线二：NeRF (神经辐射场) — 质量与速度的权衡**\
NeRF同样能从视频重建高质量场景，在水下考古等场景已有成功应用。针对水下环境，`SeaThru-NeRF` 通过水下特定的校正，在几何精度上表现出色。

- **Unity集成**：已有成熟的工作流（如通过 `immersive-ngp`）将NeRF模型导入Unity和VR中。
- **主要局限**：传统NeRF的训练和渲染速度较慢，尽管有改进，但对于需要实时交互的VR应用，**3DGS在速度上通常更具优势**。

**当时答复**

已新建场景：[UnderwaterReconstruction.unity](</../../../Assets/Reconstruction/Scenes/UnderwaterReconstruction.unity)。

打开后运行：

- 按 **1**：3DGS，支持训练 PLY 导入、GPU 排序和球谐颜色。
- 按 **2**：NeRF 烘焙体渲染，用画质取舍减少实时计算。
- WASD 移动，Q/E 升降，右键观察；已接入现有 PICO 头部跟踪。

Unity 编译及 **14 项检查通过**，两条路径均成功渲染。当前内容是合成演示，尚未训练真实水下场景，也尚未实测头显 75 FPS。

后续推荐优先训练 **3DGS**：

1. 拍摄静态区域，提取约 200–300 张清晰、多角度照片。
2. 用 COLMAP 求相机位姿，再用 Splatfacto 先训练 **7,000 步**。
3. 导出 PLY，通过 `Tools > Reconstruction > 2 Import trained data` 导入，先用 **5万–10万 Gaussian** 测试。
4. 需要 NeRF 对照时，共用数据训练 Nerfacto，再用已提供的脚本烘焙导入。

完整环境安装、训练命令、导出和性能调优步骤已写入：[中文训练教程](</../../../RECONSTRUCTION_TRAINING.md)。

## 第 2 轮 · 2026-10-26 13:54

**用户**

现在继续打开3DGS

## 第 3 轮 · 2026-10-26 13:56

**用户**

现在继续打开3DGS的github项目，并完善修改场景里面，然后帮我找一下训练的素材和帮我总结出如何进行下一步训练

**当时答复**

已拉取并接入 [UnityGaussianSplatting 官方项目](https://github.com/aras-p/UnityGaussianSplatting)，固定使用兼容当前 Unity 2022／URP14 的 **v1.0.0**。

[重建场景](</../../../Assets/Reconstruction/Scenes/UnderwaterReconstruction.unity) 已用 **DX12** 打开并验证官方渲染成功。点击 **Play**：`1` 查看 3DGS，`2` 查看 NeRF，`3` 切换官方／兼容渲染器。已修复机械臂预览相机覆盖重建视角的问题。

已准备和找到这些训练素材：

| 素材 | 用途 |
|---|---|
| [本地合成素材](</../../../TrainingData/synthetic_sand_torus) | 已生成48张图像、相机参数及初始化点云，无需 COLMAP，可先验证训练流程 |
| [SeaThru-NeRF 原作者数据](https://github.com/deborahLevy130/seathru_NeRF#dataset---photos-credit---matan-yuval) | 真实水下多视图素材，作者提供下载入口和相机数据；完整包尚未下载 |
| [Nerfstudio poster](https://drive.google.com/file/d/1FceQ5DX7bbTbHeL26t0x6ku56cwsRs6t/view) | 非水下的小场景，用于通用训练对照 |

下一步建议：

1. **先配置独立 CUDA 环境**：你的4070 Laptop有8GB显存，但当前 PyTorch 是CPU版，暂时不能GPU训练。
2. 用本地合成素材跑 **Splatfacto 7,000步、SH1**，确认训练和导出正常。
3. 换一个 SeaThru 水下场景，复用作者位姿训练。
4. 导出 PLY，用新增工具补齐官方格式，再导入Unity；先以 **25万 Gaussian** 测试性能。

完整安装说明、训练命令和导入步骤：[下一步训练教程](</../../../RECONSTRUCTION_NEXT_STEPS.md)。

已通过14项Unity检查和5项Python检查；真实水下训练与头显75 FPS尚未验收。
