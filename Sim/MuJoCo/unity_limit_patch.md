# Unity WA100 拇指限位补丁

下表为补丁前从 `UnderwaterRadarSurveyEditable.unity` 读出的两套 WA100 有效限位。单位为度。

| 关节 | Unity 补丁前 | URDF 换算后 | 差异与建议 |
| --- | --- | --- | --- |
| `Thumb_J1_Yaw` 对应 `Thumb_J1` | −45 至 +45 | −89.95438 至 0 | 对掌侧过窄，反向侧过宽。建议 `lowerLimit = -89.95438`、`upperLimit = 0`。 |
| `Thumb_J1_Pitch` | 0 至 65 | 无 | URDF 无此关节。见 A/B 选项。 |
| `Thumb_J2` | 0 至 89.95438 | 0 至 89.95438 | 一致 |
| `Thumb_J3` | −89.95438 至 0 | −89.95438 至 0 | 一致 |
| `Index_Finger_J1` | 0 至 89.95438 | 0 至 89.95438 | 一致 |
| `Index_Finger_J2` | 0 至 89.95438 | 0 至 89.95438 | 一致 |
| `Middle_Finger_J1` | 0 至 89.95438 | 0 至 89.95438 | 一致 |
| `Middle_Finger_J2` | 0 至 89.95438 | 0 至 89.95438 | 一致 |
| `Ring_Finger_J1` | 0 至 89.95438 | 0 至 89.95438 | 一致 |
| `Ring_Finger_J2` | 0 至 89.95438 | 0 至 89.95438 | 一致 |
| `Little_Finger_J1` | 0 至 89.95438 | 0 至 89.95438 | 一致 |
| `Little_Finger_J2` | 0 至 89.95438 | 0 至 89.95438 | 一致 |

`Thumb_J1` 使用 `q_Unity = q_URDF = −q_MJCF`。厂商 Grasp 中 MJCF 的 +75° 对应 Unity 的 −75°。脚本修改水池与海底两套手的 mapper 下限、上限，以及其引用的 ArticulationBody `m_XDrive` 下限、上限，共八个数值。若以后在 Unity 调用会重建映射的 `UseHandDriverMappings()`，应复查现场限位，该函数的预设仍为 ±45°。

## Pitch 选项

- **A** 删除独立 `Thumb_J1_Pitch` ArticulationBody、对应 xDrive 和映射。将其下的指节和网格移到正确父节点时保持零位变换。
- **B** 保留视觉枢轴，将它从重定向映射、闭合度和物理驱动中排除。对比 URDF 或 MuJoCo 时将该轴置零。

## 执行与验证

在工程根目录运行 `pwsh -File Tools/Fix-Wa100ThumbLimit.ps1` 可预览，脚本会打印两个实际匹配的 `Thumb_J1_Yaw` 和引用的 ArticulationBody ID。由 `-Apply` 执行写入，并先在同一盘的 `Logs/MuJoCo/WA100-limit-before.unity.bak` 保存原始场景。`-Python` 可指定装有 MuJoCo、NumPy 和 Pillow 的解释器。

`-ScenePath` 可指定副本。应用前后脚本都会用显式 `verify_wa100.py --scene` 读取目标文件，并记录绝对路径和 SHA256。全握误差从约 30.0° 降到两套手均 ≤0.05° 且 `pass` 才通过。失败时停止并恢复原场景，保留备份。

- [临时副本前后对照](unity_limit_temp_copy.json)
- [正式场景前后对照](unity_limit_official.json)

来源为场景内的 [水池 WA100 mapper](../../Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity#L105223)、[海底 WA100 mapper](../../Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity#L105463) 和 [URDF 限位表](limit_source.md)。
