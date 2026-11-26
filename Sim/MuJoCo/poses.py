"""Six-channel pose commands in degrees, before applying the URDF limits."""

import math


# 厂商 Grasp 预设，顺序为拇指对掌、拇指屈曲、食指、中指、无名指、小指。
VENDOR_GRASP_DEG = (75, 50, 60, 90, 90, 90)


def control_at_percent(percent, profile="vendor_grasp", *, angle_deg=60):
    """Interpolate from open to a profile endpoint at 0–100 percent."""
    if not math.isfinite(percent) or not 0 <= percent <= 100:
        raise ValueError("percent must be in [0, 100]")
    if profile == "vendor_grasp":
        endpoint = VENDOR_GRASP_DEG
    elif profile == "uniform":
        if not math.isfinite(angle_deg) or not 0 <= angle_deg <= 90:
            raise ValueError("uniform angle must be in [0, 90] degrees")
        endpoint = (angle_deg,) * 6
    else:
        raise ValueError(f"Unknown pose profile: {profile}")
    return tuple(percent / 100 * angle for angle in endpoint)


POSE_PROFILES = {
    "open": ("vendor_grasp", 0),
    "half": ("vendor_grasp", 50),
    "full": ("vendor_grasp", 100),
    "grasp": ("uniform", 100),
}
POSES = {name: control_at_percent(percent, profile) for name, (profile, percent) in POSE_PROFILES.items()}
