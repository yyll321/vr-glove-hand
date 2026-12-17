"""Offline colour and landmark checks on USB glove recordings. Never open a camera."""
import csv
import json
import os
from pathlib import Path

import cv2
import numpy as np


ROOT = Path(__file__).resolve().parents[1] / "Logs/MuJoCo/GloveVision"


def table(d, name):
    with (d/name).open(encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def photo(filename):
    frame = cv2.imdecode(np.frombuffer(filename.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise ValueError(f"Could not read {filename}")
    return frame


def blue_mask(im):
    b, g, r = cv2.split(im.astype(np.int16))
    return (b > 50) & (b-g > 24) & (b-r > 29)


def contour_gap(im, roi, side=False):
    """Minimum projected outline distance in an explicitly selected two-fingertip crop."""
    x,y,w,h = roi
    if min(x,y)<0 or min(w,h)<25 or x+w>im.shape[1] or y+h>im.shape[0]:
        raise ValueError("Invalid fingertip crop")
    patch = im[y:y+h,x:x+w]
    b,g,r = cv2.split(patch.astype(np.int16))
    if side:
        # Thumb enters on the left, index enters along the top. Reject ambiguous entry paths.
        mask = ((g<80)&(b>=r+22)).astype(np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3,3),np.uint8))
        _, cc, stats, _ = cv2.connectedComponentsWithStats(mask)
        ids = [j for j in range(1,len(stats)) if stats[j,4]>=100]
        left = [j for j in ids if np.any(cc[h//3:,:6]==j)]
        top = [j for j in ids if np.any(cc[:5,w//5:-6]==j)]
        if len(left)!=1 or len(top)!=1:
            return None
        dist = cv2.distanceTransform(np.uint8(cc != left[0]), cv2.DIST_L2, 5)
        return round(max(0.,float(dist[cc==top[0]].min()) - 1.), 1)
    mask = ((g < 78) & (b >= r)).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3,3),np.uint8))
    _, cc, stats, _ = cv2.connectedComponentsWithStats(mask)
    # The two digits enter at the top of this manually framed crop.
    labels = [i for i in range(1,len(stats)) if stats[i,4] >= 130 and np.any(cc[:8] == i)]
    if len(labels) == 2:
        dist = cv2.distanceTransform(np.uint8(cc != labels[0]), cv2.DIST_L2, 5)
        return round(max(0.,float(dist[cc==labels[1]].min()) - 1.), 1)
    if len(labels) == 1 and stats[labels[0],2] > .53*w and stats[labels[0],3] > h*.42:
        return 0.
    return None


def inspect_pairs(folder, boxes):
    """Offline cross-check only. The hand's framing must be checked for each pair."""
    pairs = table(folder,"pairs.csv")
    events = [e for e in table(folder,"events.csv") if e["label"] in ("hover","touch")]
    if len(boxes)*2!=len(events):
        raise ValueError("Specify one reviewed crop per pair")
    results = []
    for i,event in enumerate(events):
        box = boxes[i//2]
        gaps = [contour_gap(photo(folder/p["image"]),box,side=True) for p in pairs
                if p["step"]==event["step"] and 250000<int(event["end"])-int(p["camera_us"])<2200000]
        valid = [v for v in gaps if v is not None]
        median = round(float(np.median(valid)),2) if len(valid)>=6 else None
        label = "ambiguous"
        if median is not None:
            if median==0:
                label = "touch"
            elif median>5:
                label = "hover"
        results.append(dict(step=int(event["step"]),crop=box,valid=len(valid),gap_px=median,
                            silhouette=label,prompt=event["label"]))
    (folder/"fingertips.json").write_text(json.dumps(results,indent=2))
    return results


def variants(im):
    mono = cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
    grey = cv2.createCLAHE(clipLimit=3.,tileGridSize=(8,8)).apply(mono)
    yield "original", im
    yield "invert", 255-im
    yield "clahe", cv2.cvtColor(grey,cv2.COLOR_GRAY2BGR)
    yield "gamma", cv2.LUT(im,(255*np.sqrt(np.arange(256)/255)).astype(np.uint8))
    # Lighten the glove against the desk. The saturated side panels anchor the detector.
    y = 255 - mono
    y[blue_mask(im)] = 190
    yield "blue", cv2.cvtColor(y,cv2.COLOR_GRAY2BGR)


def audit(d, crop):
    os.environ.setdefault("MPLCONFIGDIR", str(ROOT/"runtime/mpl"))
    import mediapipe as mp
    v = mp.tasks.vision
    base = mp.tasks.BaseOptions(model_asset_buffer=(ROOT/"runtime/hand_landmarker.task").read_bytes())
    cfg = v.HandLandmarkerOptions(base_options=base,num_hands=2,min_hand_detection_confidence=.27,
                                  min_hand_presence_confidence=.34)
    rows = []
    cs = table(d, "camera.csv")
    x,y,w,h = crop
    with v.HandLandmarker.create_from_options(cfg) as detector:
        for e in table(d,"events.csv")[1:]:
            for shift in (1800000,1100000,450000):
                k = min(cs,key=lambda a:abs(int(a["us"])-(int(e["end"])-shift)))
                im = photo(d/k["image"])[y:y+h,x:x+w]
                im = cv2.copyMakeBorder(im,35,35,35,35,cv2.BORDER_CONSTANT,value=(120,120,120))
                blue = cv2.dilate(blue_mask(im).astype(np.uint8),np.ones((17,17),np.uint8))
                counts = {}
                for label,variant in variants(im):
                    rgb = cv2.cvtColor(variant,cv2.COLOR_BGR2RGB)
                    hits = detector.detect(mp.Image(image_format=mp.ImageFormat.SRGB,data=rgb))
                    valid = False
                    for hand in hits.hand_landmarks:
                        ix = np.array([[round(a.y*(len(im)-1)),round(a.x*(im.shape[1]-1))] for a in hand])
                        if ((ix>=0)&(ix<im.shape[:2])).all() and blue[tuple(ix.T)].sum() >= 3:
                            valid = True
                    counts[label] = int(valid)
                rows.append(dict(image=k["image"],step=e["step"],**counts))
    result = dict(crop=crop, n=len(rows), hits={k:sum(r[k] for r in rows) for k in counts}, rows=rows)
    (d/"colour-check.json").write_text(json.dumps(result,indent=2))
    return result["n"], result["hits"]
