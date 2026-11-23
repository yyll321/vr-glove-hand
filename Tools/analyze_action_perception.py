"""Audit real Unity CPU traces and export engineering figures, not human results."""
from pathlib import Path
from collections import defaultdict
import csv
import json
import statistics
import shutil
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

root=Path(__file__).resolve().parents[1]
review_dir=root/'Logs/ActionPerception/Review'
review=json.loads((review_dir/'review.json').read_text(encoding='utf-8-sig'))
if not review['passed']:
    raise SystemExit('Latest Unity review is not passing')
out=root/'Documentation/figures/part1-action-loop'
out.mkdir(parents=True,exist_ok=True)
def rows(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
def pct(values,p):
    values=sorted(values)
    return values[min(len(values)-1,int((len(values)-1)*p))] if values else None
audits=[]
series=[]
for folder in review['trials']:
    trial=Path(folder);d=trial/'action-loop'
    condition=json.loads((d/'conditions.json').read_text())
    if 'powerReferenceW' not in condition:
        raise SystemExit('Calibration metadata is missing from this run')
    shared=rows(d/'shared-samples.jsonl')
    deliveries=rows(d/'channel-deliveries.jsonl')
    contacts=[r for r in shared if r['source']=='scripted_geometry' and r['stage']=='sand']
    byseq=defaultdict(list)
    for delivery in deliveries:
        byseq[delivery['sequence']].append(delivery)
    coherent=0
    for group in byseq.values():
        if {r['channel'] for r in group}=={'Visual','Audio','Haptic'}:
            assert len({r['sourceAt'] for r in group})==1
            coherent+=1
    assert coherent>0
    metrics={}
    for channel in ('Visual','Audio','Haptic'):
        group=[r for r in deliveries if r['channel']==channel]
        observed=[(r['issuedAt']-r['sourceAt'])*1000 for r in group]
        lateness=[r['cpuLatenessMs'] for r in group]
        metrics[channel]={'requestCount':len(group),'cpuDelayMedianMs':statistics.median(observed) if observed else None,
                          'cpuLatenessP95Ms':pct(lateness,.95),'injectedDelayMs':0 if channel=='Visual' else condition['audioDelayMs'] if channel=='Audio' else condition['hapticDelayMs']}
    audits.append({'trial':str(trial),'condition':condition,'completeSharedSequences':coherent,'channels':metrics,
                   'scope':'Scripted geometry and CPU request time. Haptic output disabled; physical synchrony and human agency unmeasured.'})
    series.append((contacts,deliveries))

plt.rcParams.update({'font.family':'Microsoft YaHei','axes.unicode_minus':False,'font.size':11,'svg.fonttype':'none'})
fig,axes=plt.subplots(3,1,figsize=(12,10),gridspec_kw={'height_ratios':[1,1,1.15]},constrained_layout=True)
contacts=series[0][0];start=min(r['producedAt'] for r in contacts)
t=[r['producedAt']-start for r in contacts]
axes[0].plot(t,[r['forceProxyN'] for r in contacts],color='#205e75',lw=2,label='虚拟阻力估计')
axes[0].set(ylabel='阻力估计 / N',xlabel='相对接触时间 / s',title='标准探针轨迹：由同一次物理观测产生反馈驱动')
axes[0].grid(alpha=.2)
axes[1].plot(t,[r['drive'] for r in contacts],color='#007d73',lw=2,label='共享驱动 q')
axes[1].plot(t,[r['pulseRateHz']/12 for r in contacts],color='#c26c25',lw=1.4,ls='--',label='计划脉冲密度 / 12（输出关闭）')
axes[1].set(xlabel='相对接触时间 / s',ylabel='归一化值',ylim=(-.03,1.03))
axes[1].legend(frameon=False,loc='upper right');axes[1].grid(alpha=.2)
labels=['A0 同步','A1 声音 +150 ms','A2 声音增益 60%']
for channel,offset,color,label in [('Visual',-.18,'#205e75','视觉请求'),('Audio',.18,'#b76b27','声音参数请求')]:
    values=[r['channels'][channel]['cpuDelayMedianMs'] for r in audits]
    axes[2].bar([i+offset for i in range(3)],values,width=.34,color=color,label=label)
    for i,v in enumerate(values):axes[2].text(i+offset,v+2,f'{v:.1f}',ha='center',fontsize=10)
axes[2].set(xticks=range(3),xticklabels=labels,ylabel='采样至程序发出请求 / ms',title='延迟只加入指定通道，增益条件保持时间调度不变')
axes[2].set_ylim(0,max(r['channels']['Audio']['cpuDelayMedianMs'] for r in audits)*1.23+10)
axes[2].legend(frameon=False);axes[2].grid(axis='y',alpha=.2)
fig.suptitle('Part 1 动作—感知闭环：Unity 工程实测',fontsize=17)
fig.supxlabel('标准脚本回放；测量 C# 请求时间。上述曲线不表示外设物理同步、真实接触力或真人临场感。',fontsize=10)
fig.savefig(out/'shared-feedback-traces.png',dpi=180)
fig.savefig(out/'shared-feedback-traces.svg')
plt.close(fig)
summary={'reviewTime':review['localTime'],'passedChecks':len(review['checks']),'trials':audits}
(out/'timing-audit.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
with (out/'timing-audit.csv').open('w',encoding='utf-8-sig',newline='') as f:
    writer=csv.writer(f);writer.writerow(['condition','channel','request_count','injected_delay_ms','cpu_delay_median_ms','cpu_lateness_p95_ms'])
    for i,audit in enumerate(audits):
        for channel,metric in audit['channels'].items():writer.writerow([labels[i],channel,metric['requestCount'],metric['injectedDelayMs'],metric['cpuDelayMedianMs'],metric['cpuLatenessP95Ms']])
shutil.copy2(review_dir/'shared-loop-sand.png',out/'shared-loop-sand.png')
print(json.dumps({'output':str(out),'passedChecks':len(review['checks']),'audioMedianMs':[round(a['channels']['Audio']['cpuDelayMedianMs'],2) for a in audits]},ensure_ascii=False))
