"""Pair USB read times and UDP receipts. Fit a glove-only classifier with a separate test recording."""
from collections import Counter
from argparse import ArgumentParser
from wa100_usb_vision import table, photo, contour_gap, blue_mask, ROOT, inspect_pairs
from wa100_glove_only import COLUMNS, GloveOnly
import numpy as np
from pathlib import Path
import json
import csv
import cv2


def write(path, value):
    path.write_text(json.dumps(value,indent=2,allow_nan=False),encoding="utf-8")


def load(folder):
    meta = json.loads((folder/"session.json").read_text())
    if not meta["complete"]:
        raise ValueError("Aborted session")
    data = table(folder,"glove.csv")
    timestamps = np.array([int(r["us"]) for r in data],dtype=np.int64)
    raw = np.array([[float(r[f"r{i}"]) for i in range(24)] for r in data])
    if (len(data)<2 or len(data)!=meta["packets"] or {r["role"] for r in data} != {meta["role"]} or not np.isfinite(raw).all()
            or np.max(abs(raw)) > 360 or not np.all(np.diff(timestamps)>0)):
        raise ValueError("Invalid glove data")
    return meta, timestamps, raw, table(folder,"events.csv")


def align(folder):
    meta,t,raw,events = load(folder)
    frames = table(folder,"camera.csv")
    ts = np.array([int(f["us"]) for f in frames],dtype=np.int64)
    if len(ts)<2 or len(ts)!=meta["frames"] or not (np.diff(ts)>0).all():
        raise ValueError("Invalid camera timestamps")
    j = np.clip(np.searchsorted(t,ts),1,len(t)-1)
    j -= (abs(ts-t[j-1]) <= abs(ts-t[j])).astype(int)
    delta = (ts-t[j])/1000
    joined = []
    last = None
    for k,frame in enumerate(frames):
        im = photo(folder/frame["image"])
        grey = cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
        mask = blue_mask(im)
        # Measure optical stability near the blue side panels, suppressing static background.
        region = cv2.dilate(mask.astype(np.uint8),np.ones((31,31),np.uint8))
        diff = cv2.absdiff(grey,last) if last is not None else np.full_like(grey,255)
        motion = cv2.mean(diff, mask=region)[0]
        last = grey
        event = next((e for e in events if int(e["start"])<=ts[k]<int(e["end"])),None)
        if not event:
            continue
        joined.append(dict(step=event["step"],prompt=event["label"],image=frame["image"],
            camera_us=int(ts[k]),glove_us=int(t[j[k]]),delta_ms=round(float(delta[k]),3),
            row=int(j[k]),motion=round(motion,2),blue=int(mask.sum())))
    if not joined:
        raise ValueError("Camera and action intervals do not overlap")
    with (folder/"pairs.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(joined[0]))
        w.writeheader()
        w.writerows(joined)
    info = dict(frames=len(ts), packets=len(t), duration_s=round(float((t[-1]-t[0])/1e6),3),
                paired=len(joined),p95_abs_ms=float(np.percentile(abs(delta),95)),max_abs_ms=float(max(abs(delta))),
                max_glove_interval_ms=float(max(np.diff(t))/1000),max_camera_interval_ms=float(max(np.diff(ts))/1000))
    write(folder/"sync.json",info)
    return joined,info


def examples(folder, roi=None):
    meta,t,raw,events = load(folder)
    pairs,_ = align(folder)
    out = []
    for e in events:
        if e["label"] in ("ready","passpen","cap"):
            continue
        if roi and e["label"] not in ("hover","touch"):
            continue
        tail = [r for r in pairs if r["step"]==e["step"] and 250000 < int(e["end"])-r["camera_us"] < 2200000
                and abs(r["delta_ms"])<=20 and r["blue"]>=150 and r["motion"]<18.]
        # Prefer a steady image with an unambiguous glove packet, not the transition.
        samples = sorted(tail,key=lambda r:r["motion"])[:10]
        label=e["label"]
        gap=None
        source="prompt + image stability"
        if roi:
            gaps=[contour_gap(photo(folder/r["image"]),roi) for r in samples]
            gaps=[v for v in gaps if v is not None]
            if len(gaps)<6:
                continue
            gap=float(np.median(gaps))
            if not (gap==0 or gap>5):
                continue
            label="touch" if gap==0 else "hover"
            source="manual ROI + projected silhouette"
        if len(samples)<6:
            continue
        centres=np.array([raw[r["row"]] for r in samples])
        out.append(dict(pose=label, angles=np.median(centres,0).tolist(),source=source,
                   gap_px=gap,session=folder.name,step=int(e["step"]),samples=len(samples)))
    return out


def evaluate(folder,model):
    # Deliberately no camera data or test-session adaptation at prediction time.
    meta,t,raw,events=load(folder)
    results=[]
    for e in events[1:]:
        rows=raw[(t>=int(e["end"])-1750000)&(t<int(e["end"])-250000)]
        if len(rows)<10 or len(rows) < .8*1500000/np.median(np.diff(t)):
            raise ValueError("Missing test hold")
        pred,distance,margin=model.predict(np.median(rows,0))
        results.append(dict(step=int(e["step"]),prompt=e["label"],pred=pred,correct=pred==e["label"],
                            distance=distance,margin=margin))
    return dict(n=len(results),correct=sum(r["correct"] for r in results),trials=results)


def train(a,b,c=None,roi=None,tips=None):
    if bool(c)!=bool(roi):
        raise ValueError("Supply C together with its reviewed crop")
    paths=[a,b]+([c] if c else [])
    role=load(a)[0]["role"]
    for d,group in zip(paths,"ABC"):
        meta=load(d)[0]
        if meta["group"]!=group or meta["role"]!=role:
            raise ValueError("Expected separate A/B/C recordings of the same role")
    trainset=examples(a)
    if tips:
        for tip in inspect_pairs(a,tips):
            if tip["silhouette"]!=tip["prompt"]:
                raise ValueError("Review ambiguous or conflicting silhouette in A")
            for row in trainset:
                if row["step"]==tip["step"]:
                    row.update(source="prompt + verified side silhouette",gap_px=tip["gap_px"])
    if len(set(r["pose"] for r in trainset)) != 11:
        raise ValueError("Not all 11 training poses have stable images. Review pairs.csv.")
    if c and roi:
        extra=examples(c,roi)
        if {e["pose"] for e in extra}!={"hover","touch"}:
            raise ValueError("C image labels are ambiguous")
        trainset+=extra
    profile=dict(version=1, role=meta["role"], columns=COLUMNS, poses=trainset)
    model=GloveOnly(profile)
    _,sync=align(b)
    report=evaluate(b,model)
    report.update(training_session=a.name, test=b.name, sync=sync, trained_pinch_axis=model.axis,
                  training=dict(Counter(e["pose"] for e in trainset)))
    write(a/"glove-only.json",profile)
    write(b/"test-score.json",report)
    write(ROOT/"glove-only.json",profile)
    write(ROOT/"test-score.json",report)
    return report


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("training",type=Path)
    p.add_argument("test",type=Path)
    p.add_argument("--objects",type=Path)
    p.add_argument("--roi",type=int,nargs=4,help="Manually checked two-tip region x y width height in C")
    p.add_argument("--tips",type=int,nargs=4,action="append",help="Repeat once per A pair, thumb left, index above")
    args=p.parse_args()
    result=train(args.training,args.test,args.objects,args.roi,args.tips)
    print(result["correct"],"/",result["n"],"glove only, scored against hold prompts")
    print([(r["prompt"],r["pred"]) for r in result["trials"]])
