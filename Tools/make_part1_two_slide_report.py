"""Two-slide progress report restricted to 2026-11-11 21:32 through 11-12 15:23.
Uses the installed editable research template's public native composition API.
"""
from pathlib import Path
import json

root=Path(__file__).resolve().parents[1]
out=root/'Documentation/part1-two-slide-source'
out.mkdir(parents=True,exist_ok=True)

def text(name,value,x,y,w,h,size=22,bold=False,color='primary'):
    return dict(kind='text',name=name,text=value,box=[x,y,w,h],size=size,bold=bold,color=color)
def shape(name,x,y,w,h,fill='tint',prst='rect'):
    return dict(kind='shape',name=name,box=[x,y,w,h],fill=fill,prst=prst)

title='让反馈连续回应操作者的动作'
nodes=[text('title',title,40,25,1200,60,42,True),
       text('subtitle','Part 1 动作—感知闭环 · 以临场感和控制感为改进目标',40,94,1200,32,22,False,'secondary')]
stages=[('操作与接触','下压、划沙、闭合'),('连续物理状态','虚拟阻力、梯度、功率'),('同源反馈','扬沙、接触声；振动可选'),('再次调整动作','观察后果，修正操作')]
for i,(head,body) in enumerate(stages):
    x=40+i*309
    nodes.extend([shape(f'flow-{i}',x,148,285,83),text(f'flow-head-{i}',head,x+14,157,257,31,24,True),text(f'flow-body-{i}',body,x+14,193,257,27,20,False,'secondary')])
    if i<3:nodes.append(shape(f'arrow-{i}',x+289,178,16,20,'primary','rightArrow'))
items=[('01  连续化','压入深度和速度决定虚拟阻力与响应强弱。'),
       ('02  共享状态','视觉、声音共用采样编号、时间与接触位置。'),
       ('03  运动参照','观察 ROV 加速度；座椅姿态仅输出参考。'),
       ('04  可测失配','设置延迟或增益偏差，记录并清理过期反馈。')]
for i,(head,body) in enumerate(items):
    y=273+i*91
    nodes.extend([text(f'measure-{i}',head,40,y,570,33,25,True),text(f'measure-body-{i}',body,40,y+39,570,42,21,False,'secondary')])
caption='图 1  闭环沙面测试场景（标准探针回放）'
source='来源：本项目 Unity 运行截图，2026-11-11'
nodes.extend([dict(kind='image',figure_index=0,slot='actual-unity-scene',name='actual-unity-scene',box=[650,263,590,369]),
              text('caption',caption,650,642,590,29,20,True),text('figure-source',source,650,677,590,25,17,False,'secondary')])
slide1=dict(layout='L16',variant='full_width',title=title,sources=[
    '项目原始研究记录 R07，2026-11-11；共享物理代理、同源多通道调度、运动参考与失配实验。',
    '图1：Documentation/figures/part1-action-loop/shared-loop-sand.png，实际 Unity 标准探针回放截图；完整原图，未改色。'],
    figures=[dict(kind='user_result',path='../figures/part1-action-loop/shared-loop-sand.png',caption=caption,source=source)],composition=nodes,
    notes='这一阶段的重点是让系统随动作连续回应。接触深度、速度与阻力决定反馈变化，多通道共用同一状态和软件时间。现有 R1-D 用于输入，主条件使用视觉和声音，振动可选。第三层已观察 ROV 加速度并导出座椅参考，没有实际运动座椅。第四层允许注入延迟和强度偏差，记录操作者何时察觉和如何调整。图中三条探针属于标准回放，不是真人抓取成功证据。')

slide2=dict(layout='L20',palette='P1',title='闭环已跑通，声音完成可听验证',
    matrix=[['对照条件','声音延迟','声音增益','比较目的'],['A0 同步','不额外增加','100%','同步参考'],['A1 时间失配','额外 150 ms','100%','延迟觉察'],['A2 强度失配','不额外增加','60%','强度变化']],
    sections=[dict(title='工程检查',body='49 项检查通过\n共享采样、时序与增益\n记录导出和状态清理'),
              dict(title='声音修复与复验',body='修复 PICO 路由与音量\n本人确认测试声、接触声\n均可听见'),
              dict(title='下一轮验证',body='重做 A0 / A1 / A2\n失配、控制感与自然度\n固定任务和校准音量')],
    takeaway='旧 A0/A2 的声音维度保持“未测”；临场感提升仍需佩戴实验验证。',
    sources=['研究记录 R07/R08 的非 WA100 内容，范围截至 2026-11-12 15:23。',
             '49 项工程检查：2026-11-11 22:31:15，Documentation/figures/part1-action-loop/timing-audit.json；2026-11-12 15:12:19 回归再次通过（原研究记录 R08）。',
             '原始本人 A0/A2 观察：2026-11-12 14:02、14:05，声音未测；之后本人回复“两种都能听见”，仅表示试听可听。',
             '排除 WA100 装配/关节修正及 15:23 后新增机械运动声、持续负载声与最新 16:25 观察结果。'],
    notes='此前 A0 与 A2 两轮因为听不见声音，声音相关比较不能用于判断反馈效果，原记录保留未测。之后修复 Windows 到 PICO 的输出路由、空间衰减和校准音量，并增加试听确认；本人确认测试声与接触声都能听见。目前可报告功能和软件调度已验证，不能据此认定临场感显著提高。下一步在相同任务和音量下比较 A0、A1、A2，分别记录反馈是否出现、失配觉察、控制感和自然程度。报告范围严格截至 11月12日15:23。')

deck=dict(scenario='progress',palette='P1',fill_style='light',visual_mode='adaptive',demo=False,duotone=False,
          footer='Part 1 阶段进展 · 截至 2026-11-12 15:23',materials=dict(papers=[]),slides=[slide1,slide2])
(out/'report.json').write_text(json.dumps(deck,ensure_ascii=False,indent=2),encoding='utf-8')
print(out/'report.json')
