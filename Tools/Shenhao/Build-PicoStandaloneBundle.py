"""Build PICO standalone releases from the packaged laptop tools and Android player."""

import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path, PurePosixPath
import shutil
import tempfile
import zipfile


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ROOT = "Shenhao-PICO-Standalone"
TEMPLATE = HERE / "PicoStandalone"
APK_NAME = "Shenhao-WaterArm-PICO.apk"
MANUAL = "PICO独立版使用手册.md"
MANIFEST = "版本清单.json"
VERSION = "0.3"
PATCH_PREFIX = f"{ROOT}-Fix-"
PATCH_ROOT = f"{PATCH_PREFIX}{VERSION}"
PATCH_NOTES = "修复说明.md"
UI_PATH = "ControlHost/ManipulatorUI/"
THREE_CDN = "https://cdn.jsdelivr.net/npm/three@0.163.0/build/three.module.js"
UI_FILES = ("index.html", "styles.css", "ui_server.py", "udp_gateway.py", "video_gateway.py", "protocal.txt")
SIM_PACKAGES = ("mujoco-core", "numpy", "glfw", "PyOpenGL")
ADB_FILES = ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll", "libwinpthread-1.dll", "NOTICE.txt", "source.properties")
COMMANDS = {"Install-PICO.cmd": "install", "Configure-PICO.cmd": "configure", "Start-Sandbox.cmd": "sandbox",
            "Start-RealArm.cmd": "real", "Check-Links.cmd": "check", "Diagnose-PICO.cmd": "diagnose"}
PATCH_FILES = ("ControlHost/manipulator_ui_link.py", "ControlHost/shenhao_monitor.js", "ControlHost/pico_control.py",
               "ControlHost/Diagnose-PICO.cmd", MANUAL, MANIFEST)
REQUIRED_FILES = {
    APK_NAME,
    *(f"ControlHost/{name}" for name in COMMANDS),
    *(f"ControlHost/ADB/{name}" for name in ADB_FILES),
    "ControlHost/Python/python.exe", "ControlHost/Python/python313._pth", "ControlHost/Python/python313.dll",
    "ControlHost/Python/python313.zip", "ControlHost/Packages/mujoco/__init__.py",
    "ControlHost/sandbox.py", "ControlHost/ManipulatorUI/index.html", "ControlHost/ManipulatorUI/src/main.js",
    "ControlHost/ArmModel/src/arm5_urdf/urdf/arm5_urdf.urdf", "RobotSide/shenhao_unity_udp.launch",
    *PATCH_FILES,
}


def copy_entry(archive, entry, folder, parts):
    if not parts or any(part in ("", ".", "..") or part.endswith((".", " ")) or
                        any(char in part for char in '\\:<>"|?*') for part in parts):
        raise ValueError(f"Unsafe archive path {entry.filename}")
    destination = folder.joinpath(*parts)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with archive.open(entry) as source, destination.open("xb") as target:
        shutil.copyfileobj(source, target)


def copy_base(archive_path, stage):
    with zipfile.ZipFile(archive_path) as archive:
        for entry in archive.infolist():
            path = PurePosixPath(entry.filename)
            if entry.is_dir() or len(path.parts) < 3 or path.parts[0] != "Shenhao-RealArm-Windows":
                continue
            parts = path.parts[1:]
            if parts[0] == "ControlHost" and (parts[1].endswith(".cmd") or parts[1] in ("control_host.py", "robot-ip.json")):
                continue
            if parts[0] not in ("ControlHost", "RobotSide"):
                continue
            copy_entry(archive, entry, stage, parts)


def copy_python_packages(destination):
    versions = {}
    for name in SIM_PACKAGES:
        package = importlib.metadata.distribution(name)
        if package.read_text("INSTALLER").strip() != "pip":
            raise ValueError(f"Use a Windows x64 pip wheel for {name}")
        versions[name] = package.version
        for entry in package.files:
            if any(part in ("..", "__pycache__") for part in entry.parts) or entry.suffix == ".pyc":
                continue
            source = package.locate_file(entry)
            target = destination.joinpath(*entry.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    return versions


def stage(args):
    target = args.stage.resolve()
    target.mkdir(parents=True, exist_ok=False)
    copy_base(args.base, target)
    host = target / "ControlHost"
    for name in ("pico_control.py",):
        shutil.copyfile(TEMPLATE / name, host / name)
    shutil.copyfile(TEMPLATE / MANUAL, target / MANUAL)
    gateway = REPO / "Sim" / "MuJoCo" / "Shenhao"
    for name in ("manipulator_ui_link.py", "shenhao_monitor.js"):
        shutil.copyfile(gateway / name, host / name)

    adb = host / "ADB"
    adb.mkdir()
    for name in ADB_FILES:
        shutil.copyfile(args.platform_tools / name, adb / name)

    runtime = host / "Python" / "python313._pth"
    runtime.write_text("python313.zip\n.\n..\n..\\Packages\n", encoding="ascii")
    versions = copy_python_packages(host / "Packages")
    for name, action in COMMANDS.items():
        (host / name).write_text(f'@echo off\nsetlocal\nchcp 65001 >nul\ncd /d "%~dp0"\n'
            f'"Python\\python.exe" -B -X utf8 pico_control.py {action}\nset "picoExit=%ERRORLEVEL%"\npause\nexit /b %picoExit%\n',
            encoding="ascii", newline="\r\n")

    (target / MANIFEST).write_text(json.dumps({"android_package": "com.boke.shenhao.waterarm", "apk_version": VERSION,
        "unity": "2022.3.15f1c1", "python": "3.13.11 x64", "local_three": "0.163.0", "sim_packages": versions},
        ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Staged the standalone laptop tools at {target}. Runtime packages: {versions}", flush=True)


def validate_apk(path):
    with zipfile.ZipFile(path) as apk:
        if "AndroidManifest.xml" not in apk.namelist() or not any(p.startswith("lib/arm64-v8a/") for p in apk.namelist()):
            raise ValueError("Not a complete Android arm64 APK")


def revised_ui(payload, root):
    local_three = UI_PATH + "vendor/three.module.js"
    if local_three not in payload:
        raise ValueError("The base standalone folder must contain its local Three.js module")
    files = [root / name for name in UI_FILES]
    files.extend(root / name for name in ("NETWORK_INTERFACES.md", "protocal.md") if (root / name).is_file())
    for folder in ("src", "config", "trajectory", "robots"):
        files.extend(path for path in (root / folder).rglob("*") if path.is_file() and "__pycache__" not in path.parts)

    payload = {name: path for name, path in payload.items()
               if not name.startswith(UI_PATH) or name.startswith(UI_PATH + "vendor/")}
    payload.update({UI_PATH + path.relative_to(root).as_posix(): path for path in files})
    payload[MANUAL] = TEMPLATE / MANUAL
    renderer_name = UI_PATH + "src/renderer.js"
    renderer = payload[renderer_name].read_text(encoding="utf-8-sig")
    if renderer.count(THREE_CDN) != 1:
        raise ValueError("Unexpected Three.js import in the new display project")
    manifest = json.loads(payload[MANIFEST].read_text(encoding="utf-8-sig"))
    manifest["manipulator_ui"] = {
        "project": root.name,
        "index_sha256": hashlib.sha256((root / "index.html").read_bytes()).hexdigest(),
        "mode": "five_axis_monitor",
    }
    overrides = {
        renderer_name: renderer.replace(THREE_CDN, "../vendor/three.module.js").encode("utf-8"),
        MANIFEST: (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
    }
    return payload, overrides


def release(args):
    source = args.stage.resolve()
    validate_apk(args.apk)
    overrides = {}
    if args.update:
        if args.ui_root:
            raise ValueError("--ui-root requires a complete standalone ZIP")
        prefix = PATCH_ROOT
        payload = {name: source / name for name in PATCH_FILES}
    else:
        prefix = ROOT
        payload = {path.relative_to(source).as_posix(): path for path in source.rglob("*")
                   if path.is_file() and path != source / APK_NAME and "__pycache__" not in path.parts
                   and path.name not in ("pico-link.json", "pico-link.tmp")}
        if args.ui_root:
            payload, overrides = revised_ui(payload, args.ui_root.resolve())
        missing = sorted(name for name in REQUIRED_FILES - {APK_NAME}
                         if name not in payload or not payload[name].stat().st_size)
        if missing:
            raise ValueError("Incomplete standalone release: " + ", ".join(missing))
    expected = payload.keys() | {APK_NAME}
    with zipfile.ZipFile(args.output, "x", zipfile.ZIP_DEFLATED, compresslevel=3, allowZip64=True) as archive:
        archive.write(args.apk, f"{prefix}/{APK_NAME}", compress_type=zipfile.ZIP_STORED)
        for name, path in sorted(payload.items()):
            if name in overrides:
                archive.writestr(f"{prefix}/{name}", overrides[name])
            else:
                archive.write(path, f"{prefix}/{name}")
        if args.update:
            archive.write(TEMPLATE / PATCH_NOTES, f"{prefix}/{PATCH_NOTES}")
            expected.add(PATCH_NOTES)
    with zipfile.ZipFile(args.output) as archive:
        if release_entries(archive, prefix).keys() != expected or archive.testzip() is not None:
            raise ValueError("Standalone release ZIP failed verification")
    with args.output.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    print(f"{args.output.resolve()} | {args.output.stat().st_size} bytes | SHA256 {digest}", flush=True)


def release_entries(archive, prefix):
    entries = {}
    windows_paths = set()
    for entry in archive.infolist():
        if entry.is_dir():
            continue
        folder, _, relative = entry.filename.partition("/")
        if folder != prefix or not relative or relative.casefold() in windows_paths:
            raise ValueError(f"Unexpected or duplicate entry {entry.filename}")
        windows_paths.add(relative.casefold())
        entries[relative] = entry
    return entries


def assemble_folder(args):
    output = args.output.parent.resolve(strict=True) / args.output.name
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    replacements = set(PATCH_FILES) | {APK_NAME}

    with zipfile.ZipFile(args.base) as base, zipfile.ZipFile(args.update) as update:
        original = release_entries(base, ROOT)
        patch_root = next((entry.filename.split("/", 1)[0] for entry in update.infolist() if not entry.is_dir()), "")
        patch_version = patch_root.removeprefix(PATCH_PREFIX)
        if not patch_version or patch_version == patch_root:
            raise ValueError("Expected a standalone update ZIP")
        patch = release_entries(update, patch_root)
        if patch.keys() != replacements | {PATCH_NOTES}:
            raise ValueError("The update ZIP does not contain the expected standalone update files")

        # Publish the completed folder once every required launcher and runtime file is present.
        with tempfile.TemporaryDirectory(prefix=".shenhao-pico-", dir=output.parent) as temporary:
            folder = Path(temporary) / output.name
            for name in sorted((original.keys() | replacements) - {MANUAL, PATCH_NOTES, "ControlHost/pico-link.json"}):
                source, entry = (update, patch[name]) if name in replacements else (base, original[name])
                copy_entry(source, entry, folder, name.split("/"))
            shutil.copyfile(TEMPLATE / MANUAL, folder / MANUAL)
            missing = sorted(name for name in REQUIRED_FILES if not (folder / name).is_file() or (folder / name).stat().st_size == 0)
            if missing:
                raise ValueError("Incomplete standalone folder: " + ", ".join(missing))
            validate_apk(folder / APK_NAME)
            manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
            if manifest.get("apk_version") != patch_version or manifest.get("android_package") != "com.boke.shenhao.waterarm":
                raise ValueError("The standalone manifest does not match the PICO release")
            folder.rename(output)

    files = [path.stat().st_size for path in output.rglob("*") if path.is_file()]
    print(f"{output} | {len(files)} files | {sum(files)} bytes", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    build = commands.add_parser("stage")
    build.add_argument("--stage", type=Path, required=True)
    build.add_argument("--base", type=Path, required=True)
    build.add_argument("--platform-tools", type=Path, required=True)
    build.set_defaults(action=stage)
    archive = commands.add_parser("zip")
    archive.add_argument("--stage", type=Path, required=True)
    archive.add_argument("--apk", type=Path, required=True)
    archive.add_argument("--output", type=Path, required=True)
    archive.add_argument("--ui-root", type=Path, help="Package an updated ManipulatorUI with local browser assets")
    archive.add_argument("--update", action="store_true", help="ship only files changed since the original standalone package")
    archive.set_defaults(action=release)
    folder = commands.add_parser("folder", help="assemble one ready-to-run folder from a standalone release and its update")
    folder.add_argument("--base", type=Path, required=True)
    folder.add_argument("--update", type=Path, required=True)
    folder.add_argument("--output", type=Path, required=True)
    folder.set_defaults(action=assemble_folder)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
