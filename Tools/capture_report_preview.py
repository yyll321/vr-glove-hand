"""Archive two real PICO preview cycles for R06 without replacing the earlier review archives."""
from pathlib import Path
import subprocess
import sys
import time
import shutil

root=Path(__file__).resolve().parents[1]
source=root/'Logs/LivePreviewReview'
destination=root/'Logs/PresenceResearch/R06'
if '--status' in sys.argv:
    adb=r'C:\Users\ASUS\AppData\Roaming\PICO_Developer_Center_Downloads\global\adb\platform-tools\adb.exe'
    capture=subprocess.run([adb,'exec-out','screencap','-p'],capture_output=True,check=True,timeout=10)
    if not capture.stdout.startswith(b'\x89PNG'):
        raise RuntimeError('Device did not return a PNG')
    path=destination/'preview-state.png'
    path.write_bytes(capture.stdout)
    print(path)
    sys.exit(0)
for run in (1,2):
    start=time.time()
    (source/'natural-demo.request').touch()
    (source/'yaw.request').touch()
    subprocess.run([sys.executable,str(source/'pair.py')],cwd=root,check=True)
    deadline=time.monotonic()+40
    while time.monotonic()<deadline:
        views=source/'views.txt'
        state=source/'play-state.txt'
        if views.exists() and views.stat().st_mtime>start and views.read_text().endswith('complete\n') and state.exists() and state.read_text()=='edit':
            break
        time.sleep(.4)
    else:
        raise RuntimeError('The owned Play cycle did not finish normally')
    archive=destination/f'connected-preview-{run}'
    archive.mkdir(parents=True,exist_ok=True)
    for path in source.iterdir():
        if path.is_file() and path.stat().st_mtime>=start and (path.suffix=='.png' or path.name in ('unity-stream.csv','phase-history.txt','views.txt','play-state.txt')):
            shutil.copyfile(path,archive/path.name)
    print(f'R06 preview {run} archived: {archive}',flush=True)
    time.sleep(3)
