"""HandDriver features only. No camera import or image features at inference."""
import json
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[1] / "Logs/MuJoCo/GloveVision"
COLUMNS = [0,1,2,3,20,5,6,9,10,13,14,17,18]
SCALE = np.array([80.,92.,95.,75.,60.,100.,80.,100.,80.,100.,80.,100.,80.])
FINGERS = [[5,6],[9,10],[13,14],[17,18]]


def learn_pinch(poses):
    """Use only verified pairs. Prefer a coherent signed change over absolute flexion."""
    by_session = {}
    for row in poses:
        if row.get("gap_px") is not None and row["pose"] in ("hover","touch"):
            by_session.setdefault(row["session"],[]).append(row)
    changes = []
    for items in by_session.values():
        items.sort(key=lambda r:r["step"])
        for a,b in zip(items,items[1:]):
            if a["pose"]=="hover" and b["pose"]=="touch" and b["step"]==a["step"]+1:
                changes.append((vector(b["angles"])-vector(a["angles"]))[:7])
    if len(changes)<2:
        return None
    median = np.median(changes,axis=0)
    consistent = np.all(np.sign(changes)==np.sign(median),axis=0)
    i = int(np.argmax(np.abs(median)*consistent))
    if not consistent[i] or abs(median[i])<.075:
        return None
    residuals = np.stack(changes)
    residuals[:,i] -= np.clip(residuals[:,i]/median[i],0.,1.)*median[i]
    return dict(channel=COLUMNS[i], delta_deg=round(float(median[i]*SCALE[i]),3), pairs=len(changes),
                envelope=float(np.max(np.linalg.norm(residuals,axis=1))))


class Pinch:
    """A temporary one-dimensional calibration, usable only in explicit pinch mode."""
    def __init__(self, axis=None):
        self.axis = axis
        self.hover = self.direction = None
        self.automatic = False
        self.status = "Hold gap 1 cm, press H"
        self.amount = 0.

    def calibrate(self, key, packets):
        if len(packets)<12:
            self.status = "Need a steady 0.5 s hold"
            return False
        samples = np.stack([vector(row)[:7] for row in packets])
        centre = np.median(samples,axis=0)
        radius = np.percentile(np.linalg.norm(samples-centre,axis=1),90)
        if radius>.09:
            self.status = "Hold still, repeat key"
            return False
        if key=="H":
            self.hover = centre
            self.noise = radius
            self.direction = None
            self.automatic = False
            self.status = "Touch gently, press T"
            if self.axis:
                i = COLUMNS.index(self.axis["channel"])
                step = self.axis["delta_deg"]/SCALE[i]
                if abs(step)>3*radius:
                    self.direction = np.zeros(7)
                    self.direction[i] = step
                    self.automatic = True
            return True
        if self.hover is None:
            self.status = "Set H first"
            return False
        delta = centre-self.hover
        if np.linalg.norm(delta)<max(.075,3*(radius+self.noise)):
            self.status = "Too similar, redo H then T"
            self.direction = None
            return False
        self.direction = delta
        self.automatic = False
        self.status = "Ready"
        return True

    def command(self, raw):
        self.amount = 0.
        if self.hover is None:
            return None
        if self.direction is not None:
            d = self.direction
            x = vector(raw)[:7]-self.hover
            fraction = float(x@d/(d@d))
            radius = self.axis["envelope"]+.05 if self.automatic else max(.18,.65*np.linalg.norm(d))
            if np.linalg.norm(x-np.clip(fraction,0.,1.)*d)>radius or fraction>2. or fraction<-.8:
                self.status = "Out of range, reopen"
                return None
            self.amount = float(np.clip((fraction-.12)/.76,0.,1.))
            self.status = f"Closure {self.amount*100:.0f}%" + ("   T: refine touch" if self.automatic else "")
        b = 30.56+4.19*self.amount
        return [80.,b,b+26.]


def vector(raw):
    a = np.asarray(raw, dtype=float)
    if a.shape != (24,) or not np.isfinite(a).all() or np.max(np.abs(a)) > 360:
        raise ValueError("Need 24 valid right-hand angles")
    return a[COLUMNS] / SCALE


class RelativeAssist:
    """Optional 200 Hz controller. A stable hover arms one relative closing movement."""
    def __init__(self, axis):
        self.axis = axis
        self.reference = None
        self.buffer = []
        self.misses = 0
        self.amount = 0.
        self.status = "Hold a gap to arm"

    def update(self, raw, prediction):
        if not self.axis:
            self.status = "No verified pairs, use H/T mode"
            return None
        label, distance, margin = prediction
        value = raw[self.axis["channel"]]/self.axis["delta_deg"]
        if self.reference is None:
            if label!="hover" or distance>.55 or margin<.09:
                self.buffer.clear()
                return None
            self.buffer.append(value)
            self.buffer = self.buffer[-100:]
            if len(self.buffer)<100 or np.ptp(self.buffer)>.22:
                return None
            self.reference = float(np.median(self.buffer))
        if label not in ("hover","touch") or distance>.85:
            self.misses+=1
            if self.misses>20:
                self.__init__(self.axis)
                return None
        else:
            self.misses=0
            # Allow slow drift towards a wider gap, never absorb a held touch.
            self.reference=max(self.reference-.002,min(self.reference,value))
            move=value-self.reference
            self.amount=float(np.clip((move-.18)/.65,0.,1.))
        self.status=f"Armed   closure {self.amount*100:.0f}%"
        b=30.56+4.19*self.amount
        return [80.,b,b+26.]


class GloveOnly:
    def __init__(self, profile):
        if profile.get("version") != 1 or profile.get("columns") != COLUMNS:
            raise ValueError("Wrong profile format")
        self.role = profile["role"]
        self.axis = learn_pinch(profile["poses"])
        self.centres = np.array([vector(s["angles"]) for s in profile["poses"]])
        self.labels = [s["pose"] for s in profile["poses"]]
        self.unique = sorted(set(self.labels))
        self.open = np.median([s["angles"] for s in profile["poses"] if s["pose"] == "open"],axis=0)
        self.fist = np.median([s["angles"] for s in profile["poses"] if s["pose"] == "fist"],axis=0)

    @classmethod
    def load(cls, path=ROOT/"glove-only.json"):
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def predict(self, raw):
        dist = np.linalg.norm(self.centres-vector(raw), axis=1)
        best = sorted((min(v for k,v in zip(self.labels,dist) if k == name),name) for name in self.unique)
        distance, label = best[0]
        margin = float(best[1][0] - distance)
        return label, float(distance), margin

    def curls(self, raw):
        vector(raw)
        x = np.asarray(raw)[FINGERS]
        zero = self.open[FINGERS]
        return np.clip(np.mean((zero-x)/np.maximum(25,zero-self.fist[FINGERS]),axis=1),0.,1.)

    def command(self, raw, prediction=None, *, static_pinch=True):
        label, distance, margin = prediction or self.predict(raw)
        q = np.zeros(6)
        q[2:] = self.curls(raw)*65
        q[:2] = np.clip([(self.open[2]-raw[2])/65, (self.open[0]-raw[0])/60],0,1)*[80,35]
        # Refuse ambiguous endpoint corrections. These are target poses of the virtual hand.
        if distance < .6 and margin > .09:
            if static_pinch and label in ("hover", "touch"):
                q[:3] = [80,30.56,56.56] if label == "hover" else [80,34.75,60.75]
            if label in ("oppose","bend","both"):
                q[:3] = [0 if label=="bend" else 80, 0 if label=="oppose" else 35, 0]
            if label == "open":
                q *= 0
        return q
