# WA100 关节限位来源

**1.57 rad 为厂商文件精度，故 90° 命令停在 89.954°。** `full` 关键帧保留厂商 Grasp 的六路命令。仿真的铰链位置与执行器应用的目标按 URDF 限位处理。

| URDF 原文含行号 | MJCF 现值 | 等价性 | 换算说明 |
| --- | --- | --- | --- |
| `Thumb_J1`，轴 +Z，`[-1.57, 0]`，[54–55 行](../../Assets/WA100_R_URDF.urdf#L54) | 轴 −Z，`[0, 1.57]` rad | 是 | `q_MJCF = −q_URDF` |
| `Thumb_J2`，轴 +Z，`[0, 1.57]`，[83–84 行](../../Assets/WA100_R_URDF.urdf#L83) | 轴 +Z，`[0, 1.57]` rad | 是 | `q_MJCF = q_URDF` |
| `Thumb_J3`，轴 −Z，`[-1.57, 0]`，[112–113 行](../../Assets/WA100_R_URDF.urdf#L112) | 轴 +Z，`[0, 1.57]` rad | 是 | `q_MJCF = −q_URDF` |
| `Index_Finger_J1`，轴 −Z，`[0, 1.57]`，[141–142 行](../../Assets/WA100_R_URDF.urdf#L141) | 轴 −Z，`[0, 1.57]` rad | 是 | `q_MJCF = q_URDF` |
| `Index_Finger_J2`，轴 −Z，`[0, 1.57]`，[170–171 行](../../Assets/WA100_R_URDF.urdf#L170) | 轴 −Z，`[0, 1.57]` rad | 是 | `q_MJCF = q_URDF` |
| `Middle_Finger_J1`，轴 −Z，`[0, 1.57]`，[199–200 行](../../Assets/WA100_R_URDF.urdf#L199) | 轴 −Z，`[0, 1.57]` rad | 是 | `q_MJCF = q_URDF` |
| `Middle_Finger_J2`，轴 −Z，`[0, 1.57]`，[228–229 行](../../Assets/WA100_R_URDF.urdf#L228) | 轴 −Z，`[0, 1.57]` rad | 是 | `q_MJCF = q_URDF` |
| `Ring_Finger_J1`，轴 −Z，`[0, 1.57]`，[257–258 行](../../Assets/WA100_R_URDF.urdf#L257) | 轴 −Z，`[0, 1.57]` rad | 是 | `q_MJCF = q_URDF` |
| `Ring_Finger_J2`，轴 −Z，`[0, 1.57]`，[286–287 行](../../Assets/WA100_R_URDF.urdf#L286) | 轴 −Z，`[0, 1.57]` rad | 是 | `q_MJCF = q_URDF` |
| `Little_Finger_J1`，轴 −Z，`[0, 1.57]`，[315–316 行](../../Assets/WA100_R_URDF.urdf#L315) | 轴 −Z，`[0, 1.57]` rad | 是 | `q_MJCF = q_URDF` |
| `Little_Finger_J2`，轴 −Z，`[0, 1.57]`，[344–345 行](../../Assets/WA100_R_URDF.urdf#L344) | 轴 −Z，`[0, 1.57]` rad | 是 | `q_MJCF = q_URDF` |
