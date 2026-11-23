"""Observe the owned Unity test and its Windows/PICO audio path. No audibility inference."""
from pathlib import Path
import subprocess
import sys
import json
import csv
import time

root=Path(__file__).resolve().parents[1]
folder=root/'Logs/AudioHandRepair'
started=time.time()
tasks=subprocess.check_output(['tasklist','/FO','CSV','/FI','IMAGENAME eq Unity.exe'],text=True,errors='replace')
pids={int(row[1]) for row in csv.reader(tasks.splitlines()) if len(row)>1 and row[0].lower()=='unity.exe'}
(folder/'review.request').write_text('after',encoding='utf-8')
peak=0.0
samples=[]
until=time.monotonic()+80
while time.monotonic()<until:
    phase=folder/'phase.txt'
    if phase.exists() and phase.stat().st_mtime>=started:
        for _ in range(6):
            result=subprocess.run([sys.executable,str(root/'Tools/inspect_audio_sessions.py')],capture_output=True,text=True,errors='replace',check=True)
            decoder=json.JSONDecoder();text=result.stdout.strip();objects=[]
            while text:
                try:
                    obj,end=decoder.raw_decode(text);objects.append(obj);text=text[end:].lstrip()
                except json.JSONDecodeError:break
            for obj in objects:
                if isinstance(obj,list):
                    for row in obj:
                        if row.get('pid') in pids:
                            samples.append(row)
                            if row.get('endpoint')=='Pico Streaming Speaker' and not row.get('muted'):
                                peak=max(peak,row.get('peak',0))
            time.sleep(.1)
        adb=r'C:\Users\ASUS\AppData\Roaming\PICO_Developer_Center_Downloads\global\adb\platform-tools\adb.exe'
        result=subprocess.run([adb,'shell','dumpsys','audio'],capture_output=True,text=True,errors='replace')
        (folder/'headset-audio.txt').write_text(result.stdout,encoding='utf-8')
        break
    time.sleep(.2)
else:raise RuntimeError('Unity did not reach its calibration phase')
report={'localTime':time.strftime('%Y-%m-%dT%H:%M:%S'),'unityPids':sorted(pids),'unityPicoEndpointPeak':peak,
        'unitySessions':samples,'passedWindowsOutput':peak>.001,
        'scope':'Windows audio-session output and Android diagnostic dump only; a wearer must confirm hearing.'}
(folder/'windows-stream-check.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'unityPicoEndpointPeak':peak,'passedWindowsOutput':peak>.001},ensure_ascii=False),flush=True)
