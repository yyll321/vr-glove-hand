"""Native MuJoCo URDF scene and transparent OpenGL overlays."""
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np
from OpenGL import GL
from PIL import Image, ImageDraw

from .state import ROOT, NAMES

URDF = ROOT / "Assets" / "WA100_R_URDF.urdf"
VIEWS = ("斜视", "掌心", "手背", "侧面", "全貌")


class UrdfHand:
    """Use MuJoCo's URDF importer for visuals, leaving the A2 servo model intact."""
    def __init__(self, dynamics):
        robot = ET.parse(URDF).getroot()
        ET.SubElement(ET.SubElement(robot, "mujoco"), "compiler", discardvisual="false",
                      fusestatic="false", strippath="true")
        assets = {}
        for link in robot.findall("link"):
            # Collision meshes are duplicates of the visuals in this URDF. Dynamics
            # and the contact guard run separately, using the project's A2 MJCF.
            for collision in link.findall("collision"):
                link.remove(collision)
            for mesh in link.findall("visual/geometry/mesh"):
                path = URDF.parent / mesh.get("filename")
                assets[path.name] = path.read_bytes()
                mesh.set("filename", path.name)
        self.model = m = mj.MjModel.from_xml_string(ET.tostring(robot, encoding="unicode"), assets)
        self.data = mj.MjData(m)
        if (m.nq, m.njnt, m.ngeom, m.nmesh) != (11, 11, 12, 12):
            raise ValueError("请检查右手模型的关节与网格数量")
        self.address = np.empty(m.nq, dtype=int)
        self.sign = np.empty(m.nq)
        for i in range(m.njnt):
            joint = m.joint(i)
            source = dynamics.joint(joint.name)
            dot = float(joint.axis @ source.axis)
            if not np.isclose(abs(dot), 1.) or not np.allclose(
                    np.sort(source.range * np.sign(dot)), joint.range):
                raise ValueError(f"{joint.name} 的轴向或行程与仿真不一致")
            self.address[joint.qposadr[0]] = source.qposadr[0]
            self.sign[joint.qposadr[0]] = np.sign(dot)
        self.active = [m.joint(name).id for name in NAMES]

    def update(self, qpos):
        self.data.qpos[:] = self.sign * qpos[self.address]
        mj.mj_forward(self.model, self.data)


class Texture:
    """RGBA layer in the same framebuffer as mjr_render. Top-left origin."""
    def __init__(self):
        self.id = int(GL.glGenTextures(1))
        self.size = None

    def paint(self, image=None, *, behind=False):
        GL.glPushAttrib(GL.GL_ALL_ATTRIB_BITS)
        GL.glMatrixMode(GL.GL_PROJECTION)
        GL.glPushMatrix()
        GL.glLoadIdentity()
        GL.glMatrixMode(GL.GL_MODELVIEW)
        GL.glPushMatrix()
        GL.glLoadIdentity()
        GL.glDisable(GL.GL_LIGHTING)
        GL.glDisable(GL.GL_FOG)
        GL.glDisable(GL.GL_CULL_FACE)
        GL.glDisable(GL.GL_SCISSOR_TEST)
        GL.glDepthMask(GL.GL_FALSE)
        if behind:
            # MuJoCo can use either reversed or conventional depth. Draw only
            # into the untouched background samples, preserving antialiased edges.
            depth = float(GL.glGetFloatv(GL.GL_DEPTH_CLEAR_VALUE))
            GL.glEnable(GL.GL_DEPTH_TEST)
            GL.glDepthFunc(GL.GL_EQUAL)
            GL.glDepthRange(depth, depth)
            GL.glDisable(GL.GL_BLEND)
        else:
            GL.glDisable(GL.GL_DEPTH_TEST)
            GL.glEnable(GL.GL_BLEND)
            GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
        # MuJoCo's shadow pass can leave texture unit 1 active.
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glDisable(GL.GL_TEXTURE_GEN_S)
        GL.glDisable(GL.GL_TEXTURE_GEN_T)
        GL.glEnable(GL.GL_TEXTURE_2D)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.id)
        if image is not None:
            if self.size != image.size:
                GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR)
                GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
                GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE)
                GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)
                GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA, *image.size, 0, GL.GL_RGBA,
                                GL.GL_UNSIGNED_BYTE, image.tobytes())
                self.size = image.size
            else:
                GL.glTexSubImage2D(GL.GL_TEXTURE_2D, 0, 0, 0, *image.size, GL.GL_RGBA,
                                   GL.GL_UNSIGNED_BYTE, image.tobytes())
        GL.glColor4f(1, 1, 1, 1)
        GL.glBegin(GL.GL_QUADS)
        for x, y in ((0, 0), (1, 0), (1, 1), (0, 1)):
            GL.glTexCoord2f(x, y)
            GL.glVertex3f(x*2-1, 1-y*2, .5)
        GL.glEnd()
        GL.glPopMatrix()
        GL.glMatrixMode(GL.GL_PROJECTION)
        GL.glPopMatrix()
        GL.glPopAttrib()

    def free(self):
        GL.glDeleteTextures([self.id])


def backdrop(width, height):
    """Quiet graphite studio background. No hand pixels are painted here."""
    y, x = np.ogrid[-.44:.56:256j, -.5:.5:384j]
    light = np.exp(-((x * 3.2)**2 + (y * 2.2)**2))
    values = np.array([32, 36, 40]) + light[:, :, None] * [58, 60, 62]
    image = Image.fromarray(values.astype(np.uint8)).resize((width, height), Image.Resampling.BILINEAR)
    pen = ImageDraw.Draw(image, "RGBA")
    # A low contrast construction grid below the working area.
    horizon = height * .54
    for j in range(-24, 25):
        x = j * height * .135
        pen.line((width/2+x*.18, horizon+height*.083, width/2+x, height), (224, 235, 246, 11))
    for j in range(1, 20):
        y = horizon + height * 1.7 / (j+2)
        if y <= height:
            pen.line((0, y, width, y), (224, 235, 246, max(1, 23-j)))
    return image.convert("RGBA")


class Scene:
    def __init__(self, dynamics):
        self.robot = UrdfHand(dynamics)
        m = self.robot.model
        m.vis.global_.fovy = 32
        m.vis.headlight.ambient[:] = (.20, .21, .22)
        m.vis.headlight.diffuse[:] = (.28, .28, .28)
        m.vis.headlight.specular[:] = (.09, .09, .09)
        m.vis.quality.shadowsize = 2048
        self.context = mj.MjrContext(m, mj.mjtFontScale.mjFONTSCALE_100)
        self.scene = mj.MjvScene(m, maxgeom=100)
        self.options = mj.MjvOption()
        self.camera = mj.MjvCamera()
        self.background = Texture()
        self.overlay = Texture()
        self.set_view(0)

    def set_view(self, index):
        self.index = index
        cam = self.camera
        cam.azimuth, cam.elevation = ((64, -6), (90, -4), (270, -4), (180, -5), (65, -12))[index]
        cam.distance = .93 if index == 4 else .54
        cam.lookat[:] = (.023, -.010, .011 if index == 4 else .09)

    def orbit(self, dx, dy, pan=False):
        cam = self.camera
        if pan:
            action = mj.mjtMouse.mjMOUSE_MOVE_V
            mj.mjv_moveCamera(self.robot.model, action, dx, dy, self.scene, cam)
        else:
            cam.azimuth -= dx*200
            cam.elevation = np.clip(cam.elevation - dy*180, -89, 89)
        self.index = -1

    def zoom(self, ticks):
        self.camera.distance = np.clip(self.camera.distance * .91**ticks, .18, 1.5)
        self.index = -1

    def lights(self):
        scene = self.scene
        # Studio lights relative to the viewer. Leave every URDF material intact.
        cam = scene.camera[0]
        right = np.cross(cam.forward, cam.up)
        for x, y, z, diffuse, specular in (
                (-.59, .83, .65, (.53, .52, .51), .23),
                (.86, .36, .46, (.39, .4, .41), .13),
                (-.45, .3, -.84, (.4, .41, .42), .22)):
            light = scene.lights[scene.nlight]
            scene.nlight += 1
            light.type = mj.mjtLightType.mjLIGHT_DIRECTIONAL
            direction = z*cam.forward - x*right - y*cam.up
            light.dir[:] = direction / np.linalg.norm(direction)
            light.pos[:] = self.camera.lookat - light.dir
            light.diffuse[:] = diffuse
            light.specular[:] = specular
            light.castshadow = 0
            light.texid = -1

    def render(self, qpos, width, height):
        hand = self.robot
        hand.update(qpos)
        mj.mjv_updateScene(hand.model, hand.data, self.options, None, self.camera,
                           mj.mjtCatBit.mjCAT_ALL, self.scene)
        self.lights()
        mj.mjr_render(mj.MjrRect(0, 0, width, height), self.scene, self.context)
        self.background.paint(backdrop(width, height) if self.background.size != (width, height) else None,
                              behind=True)

    def anchors(self, width, height):
        # Project the actual URDF joint pivots with the current stereo-averaged camera.
        cam = mj.mjv_averageCamera(*self.scene.camera)
        points = self.robot.data.xanchor[self.robot.active] - cam.pos
        scale = height * .5 * cam.frustum_near / cam.frustum_top / (points @ cam.forward)
        x = width/2 + (points @ np.cross(cam.forward, cam.up)) * scale
        y = height/2 - (points @ cam.up) * scale
        return np.column_stack((x, y))

    def screenshot(self, path, width, height):
        pixels = np.empty((height, width, 3), dtype=np.uint8)
        mj.mjr_readPixels(pixels, None, mj.MjrRect(0, 0, width, height), self.context)
        path.parent.mkdir(exist_ok=True, parents=True)
        Image.fromarray(pixels[::-1]).save(path)

    def close(self):
        self.overlay.free()
        self.background.free()
        self.context.free()
