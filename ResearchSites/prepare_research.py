import json
from pathlib import Path

root = Path(__file__).resolve().parent
research = json.loads((root / 'literature-research.json').read_text(encoding='utf-8-sig'))
supplement = json.loads((root / 'literature-supplement.json').read_text(encoding='utf-8-sig'))
papers = research['papers'] + supplement['papers']
for p in papers:
    p['publicationTypeOriginal'] = p['type']
    p['type'] = '预印本' if ('预印本' in p['type'] or 'arxiv.org' in p['url'] and '期刊' not in p['type']) else '会议' if '会议' in p['type'] else '期刊'
    p['contribution'] = p.get('summary', '')
    p['uncertainty'] = '；'.join(p.get('verify', []))
    p['verification'] = p.get('evidence', '待核实')
    p['evaluation'] = p.get('evaluation', '全文实验设计、样本量、统计结果待逐项提取；本轮仅书目和摘要层面检索。')
    p['priority'] = p.get('priority', 3) * 20
    p.update(status='未读', favorite=False, notes='')
    if p['type'] != '期刊':
        p['jif'] = p['jifYear'] = None

ideas = [
    dict(title='低能见度下的可靠性感知反馈一致性', priority='主线候选 · 先做可解释规则', status='门控原型已实现，效果待验证', description='基于手套接收新鲜度、控制器与头部跟踪状态，门控接触视觉标记与空间短音。下一步加入可见度与接触阶段，减少过时或相互矛盾的提示。', resources='R1-D关节数据 + PICO跟踪 + Unity接触代理；无需实体机器人。', gap='当前仅是布尔规则，尚无校准概率、可见度估计和延迟补偿。需证明水下沙中操作的特定收益，不能将通用置信度仲裁当作新颖。', test='原系统 / 固定视听 / 可靠性门控，分能见度与输入延迟；IPQ主终点，NASA-TLX、SSQ和任务表现次终点。', prior='RA-L 2025 confidence-aware arbitration；2023水下感觉增强；SubSense；MR-UBi。'),
    dict(title='接触意图—实际手型差异的具身提示', priority='第二阶段 · 避免穿透与错误能动感', status='设计候选，未实现', description='保留实际碰撞手型，用短时局部轮廓或微小指令标记展示命令与物理接受角度的差异；只在受阻且可靠时提示。', resources='现有 RequestedTarget、实际 articulation 角度与包络抓取状态。', gap='双手模型、重定向和视觉伪触觉都有先例；需比较持续幽灵手与选择性局部提示的注意负担和能动感。', test='静态障碍 / 沙中插入 / 受阻释放；测能动感、手型误差、误释放率与注意切换。', prior='DexPilot类重定向、可穿戴多感官综述、个体化触觉学习。'),
    dict(title='事件驱动的可辨识水下多感官语义', priority='可新增措施 · 与主线分开消融', status='接触视觉/短音原型，其余待实现', description='将接触开始、稳定抓持、滑脱风险与自然释放编码为少量可辨识事件；增加短时标定与触发冷却，避免连续叠加声音和震动。', resources='现有接触/抓持事件、PICO空间音频和控制器震动；手套执行器能力待核。', gap='不是简单叠加通道；需证明选择性调度比固定全部增强更清晰，且不增加认知负荷。', test='反馈识别准确率、误报与漏报、事件请求间隔、IPQ和NASA-TLX；真实到达时差需外部测量。', prior='Nature Communications个体化手套；JFR 2025横流触觉；2026-11认知负荷反例。'),
    dict(title='任务相关的视角过渡与头部稳定', priority='现有体验持续改进', status='待设备诊断与对照', description='保持头部姿态低延迟直通，比较固定第一人称、固定外视角与平滑任务视角；不将头部跟踪数据强行平滑。', resources='现有双画面、PICO位姿与Unity场景；3DGS仅为已安装依赖。', gap='2026已有水下3DGS动态视角预印本，不能宣称首创。若使用过渡策略，需要遮挡与注意切换的针对性对照。', test='侧后方观察、遮挡抓取、视角切换；晕动、完成时间和空间临场感分别测量。', prior='3DGS dynamic viewpoint subsea framework, arXiv:2607.13067。'),
]
state = dict(schemaVersion=1, retrievedAt='2026-11-09', papers=papers,
    facets={k:sorted({v for p in papers for v in p[k]}) for k in ('topics','methods','scenarios')},
    ideas=ideas,
    queue=[dict(title=q['priority']+' · '+q['goal'], query=q['query'], scope=' / '.join(q['sources'])+' · 2022—2026，截至2026-11-09', note='待执行并记录命中数、去重、全文排除与新颖性证据。', done=False) for q in research['searchQueue']],
    views=[], log=[dict(date='2026-11-09',status='已实现，待设备验证', title='文献基线与接触事件视听原型',body='改进方向：持续改进接触、视听、响应、视角四维体验，同时评估新反馈。\n修改内容：21篇首轮文献、筛选与对比、D1云端记录；新增独立Unity接触门控和试次记录器。\n新增创新点：可靠性门控仅为工程原型，研究贡献待查新与对照。\n待验证：设备佩戴、声音与标记到达、实际帧时、用户临场感与认知负荷。\n已经验证：见项目唯一Markdown日志中的实际检查结果。\n任务：沙中插入、包络抓取、抬升12cm、张手自然释放。\n难点：虚拟接触代理与真实触觉能力、因果归因、晕动与练习效应。\n任务指标：成功/失败、时间、误抓/误释放、路径长度、IK误差。\n评价指标：IPQ主要终点；NASA-TLX、SSQ、任务指标与工程指标分开。\n技术路线：冻结基线→先导→单因素消融→功效分析→平衡顺序的正式实验。')])
(root / 'presence-lab/src/seed.json').write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
print(f'Prepared {len(papers)} source-linked records; years {min(p["year"] for p in papers)}-{max(p["year"] for p in papers)}')
