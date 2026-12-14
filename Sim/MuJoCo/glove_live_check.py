"""Prompt a fresh wearing trial. Save only complete, single-sender right-hand UDP frames."""
import csv
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
import socket
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Tools"))
from handdriver_packet import parse_packet

OUTPUT = ROOT / "Logs/MuJoCo/ObjectBridge/GlovePrecision/Live"
KEYS = tuple(f"r{i}" for i in range(24))
WRISTS = ("手腕平放", "手腕略向上抬，约 25°，保持舒适")
POSES = [
    ("open", "五指自然张开"),
    ("oppose", "拇指根充分对掌，拇指伸直"),
    ("both", "保持对掌，再弯曲拇指，四指不动"),
    ("reset", "五指张开，拇指根回到掌缘"),
    ("curl", "拇指根不动，只弯拇指"),
    ("hover", "拇指和食指尖相对，留 1 厘米"),
    ("touch", "两指尖轻触，保持，不用力"),
    ("release", "完全松开，五指自然张开"),
]
ROUNDS = 3
SECONDS = 5.
PLAN = [(w, r, key, prompt, SECONDS if r else 5.) for w in range(len(WRISTS))
        for r in range(ROUNDS + 1) for key, prompt in
        (POSES if r else [("neutral", "调整手腕，五指放松张开，保持校零")])]


def protocol(rounds, pinch_only):
    return [step for step in PLAN if step[1] <= rounds and
            (not pinch_only or (step[0] == 0 and step[2] in ("neutral", "hover", "touch", "release")))]


def capture(role, rounds, pinch_only=False):
    import tkinter as tk
    from tkinter import ttk
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    sock.bind(("127.0.0.1", 5555))
    sock.setblocking(False)
    window = tk.Tk()
    window.title("WA100  ·  右手独立实戴验收")
    window.geometry("820x460")
    window.attributes("-topmost", True)
    def label(size, color):
        item = tk.Label(window, font=("Microsoft YaHei", size), fg=color, wraplength=800)
        item.pack(pady=7)
        return item
    status = label(13, "#426178")
    wrist = label(17, "#115768")
    title = label(24, "#102e4b")
    timer = label(22, "#14785b")
    progress = ttk.Progressbar(window, length=700, maximum=len(PLAN))
    progress.pack(pady=7)
    hint = label(14, "#465061")
    plan = protocol(rounds, pinch_only)
    progress.config(maximum=len(plan))
    wrist.config(text="平腕  ·  3 轮  ·  每步 5 秒" if pinch_only else f"右手  ·  两种腕姿各 {rounds} 轮  ·  每步 5 秒")
    title.config(text="先平放手腕，五指自然张开")
    hint.config(text="看到提示后慢慢做到位，保持到下一步。关闭窗口可中止。")
    stream = folder = writer = sender = None
    latest = written = start = begin = 0.
    phase = 0
    def start_run():
        nonlocal folder, stream, writer, begin, start
        if time.monotonic() - latest >= .2 or stream:
            return
        folder = OUTPUT / datetime.now().strftime("%Y%m%d-%H%M%S")
        folder.mkdir(parents=True)
        stream = (folder / "frames.csv").open("x", newline="", encoding="utf-8")
        writer = csv.writer(stream)
        writer.writerow(("t_us", "role", "wrist", "round", "pose", *KEYS))
        begin = start = time.monotonic()
        button.pack_forget()
        print("START", folder, flush=True)
    button = ttk.Button(window, text="开始实戴采集", command=start_run, state="disabled")
    button.pack(ipady=6, ipadx=35)
    def tick():
        nonlocal phase, sender, start, latest, written
        values = None
        for _ in range(100):
            try:
                data, source = sock.recvfrom(65535)
            except BlockingIOError:
                break
            if sender and sender != source:
                continue
            for name, angles in parse_packet(data):
                if name == role and all(k in angles and abs(angles[k]) <= 360 for k in KEYS):
                    sender = source
                    values = [angles[k] for k in KEYS]
        now = time.monotonic()
        if values is not None:
            latest = now
        fresh = now - latest < .2
        status.config(text=f"角色 {role}   ·   右手 24 路在线" if fresh else "等待右手数据，请检查 HandDriver 和 UDP 5555")
        if not stream:
            if not fresh:
                sender = None
            button.config(state="normal" if fresh else "disabled")
        elif not fresh or now - (written or begin) >= .2:
            # A long gap invalidates a continuous trial. Don't prompt the
            # wearer to finish a run the scorer would have to discard.
            title.config(text="推流中断，已保留中断前的记录")
            timer.config(text="本轮不评分")
            hint.config(text="检查右手套推流后重新运行。")
            stream.flush()
            window.after(5000, window.destroy)
            return
        else:
            w, r, key, prompt, duration = plan[phase]
            if now - start >= duration:
                stream.flush()
                phase += 1
                if phase == len(plan):
                    title.config(text="采集结束，可以放松右手")
                    hint.config(text="已保存。窗口将自动关闭，随后进行物理回放评分。")
                    timer.config(text="")
                    progress["value"] = phase
                    window.after(2300, window.destroy)
                    return
                start = now
                w, r, key, prompt, duration = plan[phase]
                if key == ("hover" if pinch_only else "open"):
                    print("WRIST", w, "ROUND", r, flush=True)
            wrist.config(text=f"{WRISTS[w]}   ·   " + (f"第 {r} / {rounds} 轮" if r else "校零"))
            title.config(text=prompt)
            timer.config(text=f"{duration - now + start:.1f} 秒")
            progress["value"] = phase + (now - start) / duration
            hint.config(text="下一步  " + (plan[phase + 1][3] if phase + 1 < len(plan) else "完成"))
            if values is not None and now - written >= .018:
                writer.writerow([round((now - begin) * 1e6) + 1, role, w, r, key, *values])
                written = now
        window.after(7, tick)
    try:
        tick()
        window.mainloop()
    finally:
        sock.close()
        if stream:
            stream.close()
    if phase != len(plan):
        raise SystemExit("Stopped before completion. No verdict.")
    print("COMPLETE", folder, flush=True)
    return folder


def read_holds(folder, profile, rounds, pinch_only=False):
    import numpy as np
    with (folder / "frames.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    groups = {}
    previous = None
    gaps = []
    for row in rows:
        key = (int(row["wrist"]), int(row["round"]), row["pose"])
        t = int(row["t_us"])
        if previous is not None:
            gaps.append(t - previous)
        previous = t
        angles = np.array([float(row[k]) for k in KEYS])
        if row["role"] != profile["role"] or not np.isfinite(angles).all() or max(abs(angles)) > 360:
            raise ValueError("Invalid packet or role mismatch")
        groups.setdefault(key, []).append((t, angles))
    plan = protocol(rounds, pinch_only)
    if list(groups) != [step[:3] for step in plan] or not gaps or min(gaps) <= 0 or max(gaps) >= 200000:
        raise ValueError("Incomplete protocol or streaming interruption. Repeat the wearing trial.")
    tails = {}
    for w, r, key, _, duration in plan:
        times = np.array([t for t, _ in groups[w, r, key]])
        tails[w, r, key] = times >= times[-1] - 750000
        if times[-1] - times[0] < (duration - .2) * 1e6 or sum(tails[w, r, key]) < 12:
            raise ValueError(f"Insufficient hold for {w} {r} {key}")
    return groups, tails, dict(role=profile["role"], frames=len(rows), duration_s=round(previous / 1e6, 2),
                               max_gap_ms=round(max(gaps) / 1000, 2))


def fit_guide(folder, profile):
    import numpy as np
    from continuous_retarget import WearingGuide
    groups, _, metadata = read_holds(folder, profile, ROUNDS)
    guide = dict(version=1, source=folder.name, other=[], hover=[], touch=[], **metadata)
    for (_, _, key), segment in groups.items():
        if key not in ("open", "oppose", "both", "curl", "hover", "touch"):
            continue
        # Avoid the first reaction and the transition to the next cue.
        end = segment[-1][0]
        samples = [a[WearingGuide.columns] for t, a in segment if 350000 < end - t < 2000000]
        center = np.median(samples, axis=0)
        guide[key if key in ("hover", "touch") else "other"].append(center.round(4).tolist())
    WearingGuide(guide, profile["role"])
    output = OUTPUT.parent / "working-guide.json"
    temp = output.with_suffix(".tmp")
    temp.write_text(json.dumps(guide, indent=2), encoding="utf-8")
    temp.replace(output)
    print("Saved local wearing guide", output)


def score(folder, profile, modes=("free", "automatic"), filename="report.json", rounds=ROUNDS, pinch_only=False):
    """Use identical frame times and a fixed Unity scene. Never train during scoring."""
    import numpy as np
    import verify_glove_precision as replay
    import object_bridge as bridge
    groups, tails, metadata = read_holds(folder, profile, rounds, pinch_only)
    base = replay.scene("Flange626")
    template = bridge.build_scene().xml
    assets = bridge.read_mesh_assets(bridge.ET.parse(bridge.MODEL).getroot())[1]
    report = dict(**metadata, pinch_only=pinch_only, labels="prompt only, no physical contact ground truth",
                  scene="Flange626 fixed wrist, new open reference per wrist", modes={})
    if "wearing" in modes:
        source = profile["wearingGuide"].source
        report.update(guide_source=source, training_replay=source == folder.name)
        if report["training_replay"]:
            print("Training replay only. This is not independent validation.", flush=True)
    for mode in modes:
        results = []
        for w in sorted({key[0] for key in groups}):
            world = bridge.ObjectWorld(template, assets, base, profile)
            def frames():
                for (wrist, r, key), segment in groups.items():
                    if wrist == w:
                        for t, angles in segment:
                            yield (r, key), replace(base, glove_role=profile["role"], glove_rx_us=t,
                                glove_angles=angles, pinch_signal=None if mode == "automatic" else 0.,
                                free_thumb=mode == "free", wearing=mode == "wearing")
            output = replay.simulate(world, frames())
            if world.data.warning.number.any() or world.retarget.status != "tracking":
                raise ValueError("Invalid tracking or simulation warning")
            for r in range(1, rounds + 1):
                hold = {k: output[r, k][tails[w, r, k]] for k, _ in POSES if (w, r, k) in groups}
                if any(not np.isfinite(h).all() for h in hold.values()):
                    raise ValueError("Non-finite simulation")
                med = {k: np.median(h, axis=0) for k, h in hold.items()}
                checks = dict(hover=med["hover"][1] >= 6. and not hold["hover"][:, -1].any(),
                              touch=0. < med["touch"][1] < 1.5 and hold["touch"][:, -1].mean() >= .8,
                              release=med["release"][1] >= 20. and not hold["release"][:, -1].any())
                if not pinch_only:
                    opp, both, curl = med["oppose"], med["both"], med["curl"]
                    checks.update(opposition=opp[3] >= 75,
                                  retain=both[3] >= max(70., opp[3] - 10.) and both[4] - opp[4] >= 15.,
                                  isolated=curl[3] <= 15. and curl[4] >= 20.)
                results.append(dict(wrist=w, trial=r, checks={k: bool(v) for k, v in checks.items()},
                    median_deg={k: values[3:9].round(2).tolist() for k, values in med.items()},
                    gap_mm={k: round(float(values[1]), 3) for k, values in med.items()},
                    contact={k: round(float(h[:, -1].mean()), 3) for k, h in hold.items()}))
            print(mode, w, "complete", flush=True)
        counts = {k: sum(trial["checks"][k] for trial in results) for k in results[0]["checks"]}
        required = ("hover", "touch", "release") if mode in ("automatic", "wearing") else tuple(counts)
        def minimum(key):
            if len(results) >= 6 and key in ("touch", "retain", "isolated", "opposition"):
                return len(results) - 1
            return len(results)
        passed = all(counts[k] >= minimum(k) for k in required)
        report["modes"][mode] = dict(passed=passed, counts=counts, trials=results)
        print(mode, counts, "PASS" if passed else "FAIL", flush=True)
    (folder / filename).write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    return report


if __name__ == "__main__":
    import argparse
    import object_bridge as bridge
    parser = argparse.ArgumentParser()
    parser.add_argument("--replay", type=Path, help="Replay a completed capture instead of starting a new one")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--short", action="store_true", help="One 5-second trial per posture, both wrist positions")
    selection.add_argument("--pinch-only", action="store_true", help="Three hover, touch and release cycles, level wrist")
    parser.add_argument("--fit", type=Path, help="Build a local guide from a separate full training session")
    args = parser.parse_args()
    profile = bridge.continuous_profile()
    if args.fit:
        fit_guide(args.fit, profile)
        sys.exit(0)
    rounds = 1 if args.short else ROUNDS
    modes = ["free", "automatic"]
    if "wearingGuide" in profile:
        modes.insert(0, "wearing")
    folder = args.replay or capture(profile["role"], rounds, args.pinch_only)
    report = score(folder, profile, modes, "replay.json" if args.replay else "report.json", rounds, args.pinch_only)
    if not all(mode["passed"] for mode in report["modes"].values()):
        sys.exit(2)
