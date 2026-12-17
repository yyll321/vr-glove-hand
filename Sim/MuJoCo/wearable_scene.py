"""Textured CC0 object meshes and an independent wearable-driven WA100 bench."""
import io
import hashlib
import json
import struct
import xml.etree.ElementTree as ET
from functools import lru_cache

import mujoco as mj
import numpy as np
from PIL import Image

from dexterity_scene import Fixture, OUT, assets, scene, solid, vec

DIR = OUT / "Objects"
OBJECTS = {
    "cap": ("plastic-water-bottle","3aa29aad0f2212837e4f285c7de549928dbef372a55c97656866ed603006905b"),
    "pen": ("ballpoint-pen","cef6e8831fb2ef560ec63eceab75ba2b24233266e13d1ff23016634262838ce4"),
}


def path_for(task):
    return DIR/(OBJECTS[task][0]+".glb")


def fetch_models():
    import urllib.request
    DIR.mkdir(exist_ok=True,parents=True)
    for task,(key,digest) in OBJECTS.items():
        path = path_for(task)
        if path.exists():
            data = path.read_bytes()
        else:
            with urllib.request.urlopen("https://mint.gg/free-3d-models/download/"+key, timeout=45) as response:
                data = response.read(8_000_001)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Unrecognized asset revision: {key}")
        if not path.exists():
            path.write_bytes(data)


@lru_cache(maxsize=2)
def geometry(task):
    # Narrow GLB decoder for the pinned files only. Never resolve remote buffer URIs.
    buf = path_for(task).read_bytes()
    if hashlib.sha256(buf).hexdigest() != OBJECTS[task][1]:
        raise ValueError("Unexpected mesh revision")
    length = struct.unpack_from("<I",buf,12)[0]
    doc = json.loads(buf[20:20+length])
    def part(i):
        view = doc["bufferViews"][i]
        a = 28+length+view.get("byteOffset",0)
        return buf[a:a+view["byteLength"]]
    def array(i, n):
        a = doc["accessors"][i]
        dtype = {5126:"<f4",5123:"<u2",5125:"<u4"}[a["componentType"]]
        return np.frombuffer(part(a["bufferView"]), dtype).reshape(-1,n)
    v = array(0,3).astype(float)
    faces = array(3,3).astype(int)
    uv = array(2,2)
    img = Image.open(io.BytesIO(part(doc["images"][0]["bufferView"])))
    img.thumbnail((1024,1024))
    png = io.BytesIO()
    img.save(png,format="PNG")
    files = {"albedo.png":png.getvalue()}
    if task=="cap":
        v = v[:,[0,2,1]]
        v[:,1] *= -1
        v *= .185/np.ptp(v[:,2])
        v[:,2] -= v[:,2].min()
        # Cut at the lower edge of the lid above the retaining ring, in metres.
        lid = v[faces,2].mean(axis=1) >= .169
        pieces = (("bottle",faces[~lid],0.),("lid",faces[lid],.177))
    else:
        v -= v.mean(axis=0)
        frame = np.linalg.svd(v,full_matrices=False)[2].T
        frame[:,-1] *= np.linalg.det(frame)
        v = v @ frame
        v *= .145/np.ptp(v[:,0])
        v -= .5*(v.max(axis=0)+v.min(axis=0))
        pieces = (("pen",faces,0.),)
    for name,tri,z0 in pieces:
        ids,idx = np.unique(tri.flatten(),return_inverse=True)
        p = v[ids]-[0,0,z0]
        lines = ["v %.9f %.9f %.9f" % tuple(x) for x in p]
        lines.extend("vt %.8f %.8f"%(u,1.-t) for u,t in uv[ids])
        lines.extend(f"f {a}/{a} {b}/{b} {c}/{c}" for a,b,c in idx.reshape(-1,3)+1)
        files[name+".obj"] = ("\n".join(lines)+"\n").encode("ascii")
    return files


def attach(asset, parent, key, pos):
    ET.SubElement(asset,"mesh",name=key,file=key+".obj")
    ET.SubElement(parent,"geom",name=key+"_skin",type="mesh",mesh=key,pos=vec(pos),
                  material="skin",contype="0",conaffinity="0",group="2")


def build(task):
    if task not in OBJECTS:
        raise ValueError(task)
    root = scene(Fixture("cap",15.35,.85,.003) if task=="cap" else Fixture("axes"))
    root.set("model","WA100 / wearable / "+task)
    world = root.find("worldbody")
    mount = world.find("body[@name='mount']")
    library = root.find("asset")
    ET.SubElement(library,"texture",name="photo",type="2d",file="albedo.png")
    ET.SubElement(library,"material",name="skin",texture="photo",specular=".16",shininess=".25")
    if task=="cap":
        # A left hand or clamp holds the bottle. Only the screw-coupled pair
        # of passive lid coordinates can move. No equality links it to the wrist.
        root.find("option").set("timestep",str(.005/15))
        root.find("equality/joint[@joint1='rise']").set("solref",".0007 1")
        for item in list(world.findall("geom")):
            if item.get("name") in ("glass","neck","fixed_index") or item.get("name","").startswith("band"):
                world.remove(item)
        mount.set("pos","-.037 .114 .256")
        part = world.find("body[@name='part']")
        part.set("pos","0 0 .181")
        work = part.find("geom[@name='workpiece']")
        for shape in list(part.findall("geom")):
            if shape is not work:
                part.remove(shape)
        work.set("size",".01535 .0079")
        work.set("rgba","0 0 0 0")
        attach(library,part,"lid",(0,0,0))
        attach(library,world,"bottle",(0,0,.004))
        for i,(lo,hi,rad) in enumerate(((0,124,32.6),(124,135,31),(135,145,27),
                                         (145,153,22),(153,161,18),(161,169,15.6))):
            solid(world,"body_"+str(i),(rad*.001,(hi-lo)*.0005),(0,0,.004+(hi+lo)*.0005),
                  "0 0 0 0")
        # A painted line on the lid makes angular motion visible.
        solid(part,"paint",(.00065,.006,.0002),(0,-.007,.0081),".97 .32 .03 1","box",visual=True)
    else:
        # Palm upwards. A completely free pen is laid across the four fingers.
        mount.set("pos","-.005 -.15 .112")
        mount.set("quat","1 -1 0 0")
        # Start diagonally with the index end within reach of the opposed thumb.
        a = np.deg2rad(-20.)/2
        part = ET.SubElement(world,"body",name="part",pos="0 -.020 .137",
                             quat=vec((np.cos(a),0,0,np.sin(a))))
        ET.SubElement(part,"freejoint",name="free_pen")
        ET.SubElement(part,"inertial",pos="0 0 0",mass=".010",diaginertia=".00000019 .00001765 .00001765")
        solid(part,"workpiece",(.0062,.062),(0,0,0),"0 0 0 0","capsule",quat="1 0 1 0",
              condim="4",priority="1",friction=".85 .00035 .00001",solref=".004 1")
        for name in ("bench","plinth"):
            world.find(f"geom[@name='{name}']").set("conaffinity","3")
        attach(library,part,"pen",(0,0,0))
    return mj.MjModel.from_xml_string(ET.tostring(root,encoding="unicode"),{**assets(),**geometry(task)})


def framing(cam, task):
    cam.lookat[:] = (0,.022,.177) if task=="cap" else (0,-.033,.119)
    cam.azimuth = 191 if task=="cap" else 118
    cam.elevation = -16 if task=="cap" else -39
    cam.distance = .54 if task=="cap" else .45
