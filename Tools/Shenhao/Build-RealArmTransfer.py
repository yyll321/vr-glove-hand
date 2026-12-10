"""Stage and archive the Windows Unity project and its companion Shenhao gateway."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import zipfile


TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parents[1]
TEMPLATE = TOOLS / "RealArmTransfer"
DISTRIBUTION = "Shenhao-RealArm-Windows"
LFS_MAGIC = b"version https://git-lfs.github.com/spec/v1\n"
PROJECT_ROOTS = ("Assets", "Packages", "LocalPackages", "ProjectSettings")
SCENE = "Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity"
PYTHON_ARCHIVE = "python-3.13.11-embed-amd64.zip"
UI_PYTHON = ("udp_gateway.py", "ui_server.py", "video_gateway.py")
SIM_FILES = ("sandbox.py", "arm_model.py", "planner.py", "protocol.py", "tactile.py", "requirements.txt")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=REPO)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def materialize_project(project, revision):
    files = ("Assets", "Packages", "ProjectSettings")
    command = ["git", "-c", "filter.lfs.process=", "-c", "filter.lfs.smudge=", "-c", "filter.lfs.required=false",
               "archive", "--format=tar", revision, *files]
    with subprocess.Popen(command, cwd=REPO, stdout=subprocess.PIPE) as source:
        with tarfile.open(fileobj=source.stdout, mode="r|*") as stream:
            stream.extractall(project, filter="data")
        # The final tar records can still fill the pipe after tarfile reaches its end marker.
        while source.stdout.read(65536):
            pass
        if source.wait() != 0:
            raise RuntimeError("git archive failed")

    git_dir = Path(git("rev-parse", "--absolute-git-dir").decode().strip())
    for path in project.rglob("*"):
        if not path.is_file() or path.stat().st_size >= 512:
            continue
        pointer = path.read_bytes()
        if not pointer.startswith(LFS_MAGIC):
            continue
        oid = re.search(rb"(?m)^oid sha256:([0-9a-f]{64})$", pointer).group(1).decode()
        size = int(re.search(rb"(?m)^size (\d+)$", pointer).group(1))
        object_path = git_dir / "lfs" / "objects" / oid[:2] / oid[2:4] / oid
        checkout_path = REPO / path.relative_to(project)
        for candidate in (object_path, checkout_path):
            if candidate.is_file() and candidate.stat().st_size == size:
                with candidate.open("rb") as file:
                    if hashlib.file_digest(file, "sha256").hexdigest() == oid:
                        shutil.copyfile(candidate, path)
                        break
        else:
            raise FileNotFoundError(f"Git LFS asset is missing or has the wrong hash: {path.relative_to(project)}")


def embed_packages(project):
    packages = project / "Packages"
    manifest_path = packages / "manifest.json"
    lock_path = packages / "packages-lock.json"
    manifest = read_json(manifest_path)
    lock = read_json(lock_path)
    cache = REPO / "Library" / "PackageCache"
    vendored = {}
    for name, entry in lock["dependencies"].items():
        source = entry["source"]
        if source in {"embedded", "local"} or name.startswith("com.unity.modules."):
            continue
        version = entry.get("hash", entry["version"])
        hits = [path for path in cache.glob(f"{name}@*") if path.is_dir() and
                (version.startswith(path.name.split("@", 1)[1]) if source == "git" else path.name == f"{name}@{version}")]
        if len(hits) != 1:
            raise FileNotFoundError(f"Expected an exact resolved package in Library/PackageCache: {name} {version}")
        package = read_json(hits[0] / "package.json")
        if package["name"] != name or (source != "git" and package["version"] != version):
            raise ValueError(f"Cached package identity mismatch: {hits[0]}")
        shutil.copytree(hits[0], packages / name, ignore=shutil.ignore_patterns(".git"))
        locator = f"file:{name}"
        manifest["dependencies"][name] = locator
        lock["dependencies"][name] = {"version": locator, "depth": 0, "source": "embedded",
                                      "dependencies": package.get("dependencies", {})}
        vendored[name] = package["version"]

    for name in ("com.unity.xr.picoxr", "com.unity.pico.livepreview"):
        source = REPO / "LocalPackages" / name
        package = read_json(source / "package.json")
        shutil.copytree(source, project / "LocalPackages" / name, ignore=shutil.ignore_patterns(".git"))
        vendored[name] = package["version"]

    write_json(manifest_path, manifest)
    write_json(lock_path, lock)
    return vendored


def configure_real_scene(project):
    scene = project / SCENE
    text = scene.read_text(encoding="utf-8")
    profile = "  useSandboxGripProfile: 1\n"
    if text.count(profile) != 1 or "  commandPort: 14560\n  feedbackPort: 14561\n  connectOnStart: 0\n" not in text:
        raise ValueError("The underwater scene does not have the expected single relay controller")
    scene.write_text(text.replace(profile, "  useSandboxGripProfile: 0\n"), encoding="utf-8", newline="\n")
    player = project / "ProjectSettings" / "ProjectSettings.asset"
    stripped = re.sub(r"(?m)^(  (?:cloudProjectId|organizationId|projectName):)[^\n]*$", r"\1", player.read_text(encoding="utf-8"))
    player.write_text(stripped, encoding="utf-8", newline="\n")


def stage_control_host(stage, resources, ui_root, catkin):
    host = stage / "ControlHost"
    shutil.copytree(TEMPLATE / "ControlHost", host)
    for launcher in host.glob("*.cmd"):
        launcher.write_text(launcher.read_text(encoding="ascii"), encoding="ascii", newline="\r\n")
    with zipfile.ZipFile(resources / PYTHON_ARCHIVE) as archive:
        files = archive.namelist()
        if "python.exe" not in files or any(Path(name).name != name for name in files):
            raise ValueError("Unexpected layout in the Python embeddable archive")
        archive.extractall(host / "Python")

    model = catkin / "src" / "arm5_urdf"
    for name in ("urdf", "meshes"):
        shutil.copytree(model / name, host / "ArmModel" / "src" / "arm5_urdf" / name)
    shutil.copyfile(model / "package.xml", host / "ArmModel" / "src" / "arm5_urdf" / "package.xml")

    monitor = host / "ManipulatorUI"
    monitor.mkdir()
    for name in (*UI_PYTHON, "index.html", "styles.css", "protocal.txt"):
        shutil.copyfile(ui_root / name, monitor / name)
    for name in ("src", "config", "trajectory"):
        shutil.copytree(ui_root / name, monitor / name)
    vendor = monitor / "vendor"
    vendor.mkdir()
    for name in ("three.module.js", "THREE-LICENSE.txt"):
        shutil.copyfile(resources / name, vendor / name)
    renderer = monitor / "src" / "renderer.js"
    source = renderer.read_text(encoding="utf-8-sig")
    cdn = "https://cdn.jsdelivr.net/npm/three@0.163.0/build/three.module.js"
    if source.count(cdn) != 1:
        raise ValueError("Unexpected Three.js import in source display project")
    renderer.write_text(source.replace(cdn, "../vendor/three.module.js"), encoding="utf-8")

    sim = REPO / "Sim" / "MuJoCo" / "Shenhao"
    for name in ("manipulator_ui_link.py", "shenhao_monitor.js", *SIM_FILES):
        shutil.copyfile(sim / name, host / name)


def prepare(args):
    revision = git("rev-parse", "--verify", args.revision).decode().strip()
    stage = args.stage.resolve()
    if stage.exists():
        raise FileExistsError(f"Staging directory already exists: {stage}")
    project = stage / "UnityProject"
    project.mkdir(parents=True)
    materialize_project(project, revision)
    print(f"Restored Unity source and verified LFS assets at {revision}", flush=True)
    vendors = embed_packages(project)
    print(f"Copied {len(vendors)} pinned packages for Unity import", flush=True)
    configure_real_scene(project)
    stage_control_host(stage, args.resources, args.ui_root, args.catkin)
    shutil.copyfile(TEMPLATE / "实机接入手册.md", stage / "实机接入手册.md")
    shutil.copytree(TEMPLATE / "RobotSide", stage / "RobotSide")
    write_json(stage / "版本清单.json", {"source_revision": revision, "unity": "2022.3.15f1c1",
              "windows_gateway_python": "3.13.11 x64", "browser_three": "0.163.0", "vendored_packages": vendors})
    print(f"Staged {revision} and {len(vendors)} exact Unity packages in {stage}", flush=True)


def archive_project(args):
    stage = args.stage.resolve()
    revision = read_json(stage / "版本清单.json")["source_revision"]
    paths = [path for name in ("ControlHost", "RobotSide") for path in (stage / name).rglob("*") if path.is_file()]
    paths.extend(path for name in PROJECT_ROOTS for path in (stage / "UnityProject" / name).rglob("*") if path.is_file())
    paths.extend(stage / name for name in ("实机接入手册.md", "版本清单.json"))
    check_folder = stage / "UnityProject" / "Assets" / "TransferReleaseCheck"
    paths = [path for path in paths if check_folder not in path.parents and path != check_folder.with_suffix(".meta")]
    output = args.output.resolve()
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite {output}")
    print(f"Writing {len(paths)} release files to {output}", flush=True)
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=3, allowZip64=True) as out:
        for path in sorted(paths):
            out.write(path, f"{DISTRIBUTION}/{path.relative_to(stage).as_posix()}")
    with zipfile.ZipFile(output) as verified:
        if verified.testzip() is not None:
            raise ValueError(f"An entry failed ZIP CRC validation: {output}")
        if len(verified.namelist()) != len(paths):
            raise ValueError("ZIP entry count differs from release manifest")
    with output.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    print(f"{revision} {len(paths)} files {output.stat().st_size} bytes SHA256 {digest} {output}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True)
    stage = sub.add_parser("stage")
    stage.add_argument("--stage", type=Path, required=True)
    stage.add_argument("--resources", type=Path, required=True)
    stage.add_argument("--ui-root", type=Path, required=True)
    stage.add_argument("--catkin", type=Path, required=True)
    stage.add_argument("--revision", default="refs/heads/codex/shenhao-arm-sandbox")
    stage.set_defaults(action=prepare)
    package = sub.add_parser("zip")
    package.add_argument("--stage", type=Path, required=True)
    package.add_argument("--output", type=Path, required=True)
    package.set_defaults(action=archive_project)
    options = parser.parse_args()
    options.action(options)


if __name__ == "__main__":
    main()
