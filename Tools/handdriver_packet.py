"""Decode HandDriver JSON role packets into finite, named angle channels."""
import json
import math
import re

ANGLE_CHANNEL = re.compile(r"[rl]\d{1,3}")


def parse_packet(datagram):
    """Yield each role from its own payload without filling missing channels."""
    try:
        roles = json.loads(datagram)
    except (ValueError, UnicodeError):
        return
    if not isinstance(roles, dict):
        return
    for role, packet in roles.items():
        if not isinstance(packet, dict) or not isinstance(packet.get("Parameter"), list):
            continue
        angles = {}
        for entry in packet["Parameter"]:
            if not isinstance(entry, dict):
                continue
            name, raw = entry.get("Name"), entry.get("Value")
            if not isinstance(name, str) or not ANGLE_CHANNEL.fullmatch(name) or isinstance(raw, bool):
                continue
            try:
                value = float(raw)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(value):
                angles[name] = value
        if angles:
            yield role, angles
