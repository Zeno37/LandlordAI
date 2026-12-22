"""Recheck completed original games and generate the local trial report."""
import argparse, json
from pathlib import Path
from collections import Counter
import results,verify_actions,replay_income
from results import run

def review(folder):
    folder=Path(folder)
    r=results.report(folder)
    v=r['live']
    if not v['runs']:return
    verify_actions.check(folder)
    checks=run.load(folder/'action_check.json')
    replay_income.report(folder)
    money=run.load(folder/'income.json')
    sessions={x['run_id']:x for x in money['sessions']}
    run.require(checks['model_sha256']==money['model_sha256']==r['model_sha256'],'模型摘要不匹配')
    run.require([x['run_id'] for x in checks['runs']]==v['run_ids'],'记录顺序不一致')
    lines=['# 20 楼原版试跑', '',
         f"**本批完成 {v['runs']} 局，{v['wins']} 胜 {v['losses']} 负。** 使用第 {r['generation']} 代的冻结策略 v{r['version']}。存档局号沿用原版计数。只统计本批已核实结局的对局。暂停后继续的同一局只计一次。",
         '',r['verdict'],'','| 环境 | 胜 / 局 | 胜率 | 95% 区间 |','|---|---:|---:|---:|']
    for key,desc in [('live','原版 20 楼'),('standard','标准模拟'),('stress','压力模拟')]:
        o=r[key];lo,hi=o['interval95']
        lines.append(f"|{desc}|{o['wins']:,} / {o['runs']:,}|{o['rate']:.2%}|{lo:.2%} – {hi:.2%}|")
    lines+=['',f"本批原版胜率与标准模拟相差 {100*r['delta_standard']:+.2f} 个百分点。原版使用精确二项区间，模拟使用 Wilson 区间。实机与模拟使用不同随机过程，无法逐局配对。区间只反映抽样波动。",
          '','## 逐局核对','','| 本批 | 存档局号 | 原版结局 | 总转数 | 结束时金币 / 租金 | 已复算候选决策 | 已核实移除 |',
          '|---:|---:|---|---:|---:|---:|---:|']
    unknown=Counter();packs=Counter();slots=0
    for n,w in enumerate(checks['runs'],1):
        rid=w['run_id']
        unknown.update(w['unknown_offers'])
        packs.update(w['retained_packs'])
        slots+=w['offer_slots']
        label='通关' if w['result']=='VICTORY' else '落败'
        balance=f"{w['coins']} / {w['rent']}" if label=='落败' else '—'
        lines.append(f"|{n}|{rid}|{label}|{w['turns']}|{balance}|{w['matching_policy_calls']}|{w['decisions'].get('remove',0)}|")
    estimates=sum(w['forecasts'] for w in checks['runs'])
    gaps=sum(w['forecast_gaps'] for w in checks['runs'])
    lines+=['','## 局内期望估计','',
           f'共 {estimates} 条动作记录带有可付租概率估计，其中 {gaps} 条预计到期金币不足。一个租期内的多次决策会分别记入，无法据此推断通关率。进入房东战、收入样本不足 4 转或没有剩余转数时不显示概率。',
           '','[查看每步预估与操作](实机复盘.html) · [完整记录 CSV](实机全程.csv)','','## 比较时要注意的差异','',
           '原版程序生成实际候选，执行结算和判定胜负。策略读取实机可见信息，使用与模拟器相同的决策函数和冻结权重。未确认的物品开关不会自动操作。程序仅在界面目标和库存均能独立核对时移除符号。读取每个符号的展示次数、永久加成和已存数值。部分道具内部计数仍不完整。']
    lines.append('主动包与已接入的开关先核实悬停名称，操作后核对存档。未核实操作会记录。')
    if unknown:
        lines+=['',f'{slots} 个候选位置中，有 {sum(unknown.values())} 个超出模型识别范围，涉及 {len(unknown)} 种名称。这些选项没有参与打分。','',
                '、'.join(f"{k} × {n}" for k,n in unknown.most_common())+'。']
    if packs:
        lines+=['','模拟器会在拿到部分物品后立即发放额外候选。以下物品在原版至少保留到了下一转，可能在此后开包。具体时间见实机决策。','',
                '、'.join(f"{k}（{n} 局）" for k,n in packs.items())+'。']
    if any('lucky_seven' in step['input']['observation']['offers']
            for w in checks['runs'] for step in run.load(folder/(str(w['run_id'])+'.json'))['actions']
            if 'input' in step and step['input']['observation']['phase']=='item'):
        lines+=['','原版曾直接给出幸运七作为物品候选。实机策略能识别它，本版模拟的物品候选池也已将其收录。']
    if v['fallbacks']:
        lines+=['','操作或观测受限的次数按记录计算。同一目标可能在连续多转重复出现。','']+[f'- {msg}，共 {n} 次。' for msg,n in v['fallbacks'].items()]
    if money['turns']:
        lines+=['','## 固定相同盘面复算金币','',
                f"从 {money['runs']} 份实机日志取出 {money['turns']} 个真实转前盘面，每个盘面模拟 {money['repeats']} 次。每转平均绝对误差为 {money['mae']:.2f} 金币，平均偏差为 {money['bias']:+.2f} 金币。对照的 {money['windows']} 个租期中，有 {money['changed']} 期会改变是否付得起租的判断。",
                '',"每局最多核对前 90 转，每期从实际期初余额重新计算。这个对照固定了已经抽到的盘面和玩家此前的行动，无法检验候选掉率、另一种选择会带来的结果或房东战完整规则。"]
    if money['excluded']:lines+=['',f"有 {len(money['excluded'])} 份收入日志未能复算，具体原因见 income.json。"]
    lines+=['','[原版和模拟明细](实机对照.txt) · [真实决策记录](实机决策.csv) · [逐期交租对照](单转核对.txt) · [逐转毛收入](单转核对.csv) · [本次冻结模型](model.json)']
    (folder/'试跑报告.md').write_text('\n'.join(lines)+'\n',encoding='utf8')
    import subprocess,sys
    subprocess.run([sys.executable,"-B",str(Path(__file__).with_name("live_report.py")),str(folder)],check=True)
    return r

if __name__=='__main__':
    if not __debug__:raise RuntimeError('必须开启核验')
    p=argparse.ArgumentParser()
    p.add_argument('folder',type=Path)
    review(p.parse_args().folder)

