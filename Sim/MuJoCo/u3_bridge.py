"""Run the U3 physics service with the existing six-axis HandDriver connection."""

import argparse
import json
from pathlib import Path

from u2_bridge import serve
from u3_scene import OUTPUT, build_scene


PORT = 15003


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--duration", type=float)
    parser.add_argument("--stop-file", type=Path)
    args = parser.parse_args()
    gate_path = OUTPUT / "gate1_static.json"
    if not gate_path.is_file() or json.loads(gate_path.read_text(encoding="utf-8"))["status"] != "pass":
        parser.error("U3 gate 1 must pass before starting the contact and lift service")
    serve(args.port, args.duration, args.stop_file, world=build_scene(), report_dir=OUTPUT)


if __name__ == "__main__":
    main()
