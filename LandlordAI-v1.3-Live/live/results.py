"""Score a frozen v0.8 batch. No VM, training directory or policy database access."""
import argparse
import hashlib
import math
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import run

SCHEMA = 'lbal-fast-v0.8-live-1'
DOMAINS = ('standard', 'stress')


def _simulations(folder, model, digest, count, threads):
    first = run.first_seed(run.FINAL, model['generation'])
    key = dict(schema=SCHEMA, engine=model['engine'], model_sha256=digest,
               generation=model['generation'], version=model['version'],
               sim_count=count, first_seed=first)
    # A changed model, simulation engine, seed range or sample size invalidates the cache.
    run.require(run.file_hash(run.BIN) == model['engine'] and model['schema'] == run.SCHEMA == 'lbal-fast-v0.8',
                '冻结模型与本地计算核心不匹配。')
    try:
        old = run.load(folder / 'summary.json')
        if all(old[k] == v for k, v in key.items()):
            cached = {label: old[label] for label in DOMAINS}
            if all(r['first'] == first and r['runs'] == count and
                   0 <= r['wins'] <= count and r['losses'] == count - r['wins'] and
                   r['rate'] == r['wins'] / count and r['interval95'] == run.wilson(r['wins'], count)
                   and 0 <= r['streak'] <= r['wins'] for r in cached.values()):
                return dict(key, **cached, simulated_at=old['simulated_at'])
    except (FileNotFoundError, KeyError, TypeError, ValueError):
        pass
    run.init()
    run.check_state(model)
    for domain, label in enumerate(DOMAINS):
        (row,), _ = run.batch([model['best']], threads, first, count, domain)
        key[label] = dict(run.summary(row), first=first, losses=count - row['wins'])
    return dict(key, simulated_at=run.now())


def _rows(path):
    if not path.exists():
        return
    with path.open(encoding='utf-8-sig') as f:
        for number, line in enumerate(f, 1):
            if line.strip():
                try:
                    row = json.loads(line)
                except ValueError:
                    row = None
                yield number, row if isinstance(row, dict) else {}


def exact_interval(w, n):
    # Two-sided Clopper-Pearson intervals for small original-game samples.
    def lower(k):
        if k==0:return 0.
        lo,hi=0.,1.
        for i in range(60):
            p=(lo+hi)/2
            tail=sum(math.comb(n,j)*p**j*(1-p)**(n-j) for j in range(k,n+1))
            if tail<.025:lo=p
            else:hi=p
        return (lo+hi)/2
    return [lower(w),1.-lower(n-w)]

def _live(path, model, digest):
    rows = list(_rows(path))
    ids = Counter(r['run_id'] for _, r in rows if type(r.get('run_id')) is int)
    bad, accepted, clean = [], [], []
    fallbacks = Counter()
    wins = turns = best = current = 0
    last = None
    for number, r in rows:
        rid = r.get('run_id')
        if type(rid) is not int or rid < 0:
            why = '记录损坏或缺少有效局号'
        elif ids[rid] > 1:
            why = '局号重复，该局全部记录暂不计分'
        elif (r.get('mode') != 'eval' or r.get('model_sha256') != digest or
              type(r.get('version')) is not int or r['version'] != model['version']):
            why = '评估模式或冻结模型不符'
        elif r.get('accepted') is not True:
            why = str(r.get('reason') or '实机验收未通过')
        elif (r.get('outcome') not in ('VICTORY', 'GAME OVER') or
              type(r.get('turns')) is not int or r['turns'] < 1 or
              not isinstance(r.get('fallbacks'), list)):
            why = '结局、转数或降级记录不完整'
        else:
            why = ''
        if why:
            bad.append(dict(line=number, run_id=rid if type(rid) is int else None, reason=why))
            current = 0
            continue
        # Do not join winning streaks across rejected records, missing IDs or restarts.
        if last is None or rid != last + 1:
            current = 0
        last = rid
        won = r['outcome'] == 'VICTORY'
        current = current + 1 if won else 0
        best = max(current, best)
        wins += won
        turns += r['turns']
        accepted.append(rid)
        if not r['fallbacks']:
            clean.append(won)
        for action in r['fallbacks']:
            name = action if isinstance(action, str) else str(action.get('reason','未分类')) if isinstance(action,dict) else str(action)
            fallbacks[name] += 1
    n = len(accepted)
    return dict(runs=n, wins=wins, losses=n - wins, turns=turns, run_ids=accepted,
                rate=wins / n if n else None, interval95=exact_interval(wins,n) if n else None,
                streak=best, current_streak=current, rejected=len(bad), exclusions=bad,
                fallback_runs=n - len(clean), fallback_count=sum(fallbacks.values()),
                fallbacks=dict(fallbacks), clean_runs=len(clean), clean_wins=sum(clean))


def _verdict(live, standard):
    # This is a conservative descriptive check for a directional gap only.
    # There is no pre-specified win-rate target or equivalence margin.
    if not live['runs']:
        return False, '还没有通过核验的原版对局。'
    if min(live['runs'], standard['runs']) < 100:
        return False, '样本较少，只作试跑记录，尚不能判断实机与标准模拟的胜率差距或稳定连胜能力。'
    if live['rejected'] or live['fallback_runs']:
        return False, '有未计分记录或动作降级，不能把胜率差异归因于模拟规则。'
    lo, hi = live['interval95']
    a, b = standard['interval95']
    if hi < a or lo > b:
        direction = '低于' if hi < a else '高于'
        return True, f'两组区间分离，本批原版胜率{direction}标准模拟胜率。差异原因仍需核查。'
    return False, '两组区间重叠，无法确定差异方向，也不能据此证明两者等效。'


def _text(report):
    live = report['live']
    lines = ['幸运房东 AI  /  20 楼原版与模拟对照',
             f"第 {report['generation']} 代   冻结策略 v{report['version']}   更新于 {report['updated_at']}",
             f"模型 SHA-256  {report['model_sha256']}", '', report['verdict'], '']
    for title, key in [('原版实机', 'live'), ('标准模拟', 'standard'), ('压力模拟', 'stress')]:
        row = report[key]
        if not row['runs']:
            lines.append(title + '    暂无有效成绩')
            continue
        lo, hi = row['interval95']
        method='精确二项' if key=='live' else 'Wilson'
        lines += [f"{title}    {row['wins']:,} 胜 / {row['runs']:,} 局    胜率 {row['rate']:.2%}",
                  f"    95% {method}区间为 {lo:.2%} 至 {hi:.2%}，最长 {row['streak']} 连胜"]
    if live['runs']:
        lines += ['', f"实机胜率减标准模拟胜率为 {report['delta_standard'] * 100:+.2f} 个百分点。",
                  f"实机共 {live['turns']:,} 转，当前 {live['current_streak']} 连胜。",
                  f"其中 {live['fallback_runs']} 局有动作降级，合计 {live['fallback_count']} 次。"
                  f"无降级对局为 {live['clean_wins']} 胜 / {live['clean_runs']} 局。"]
    if live['fallback_runs']:
        lines.append('主成绩包含已核验的降级对局。缺少观察信息、未识别的候选及未执行的管理动作均计入下表。')
        lines.extend(f"    {name}  × {count}" for name, count in live['fallbacks'].items())
    if live['rejected']:
        lines.append(f"另有 {live['rejected']} 条记录未计入胜负，实机结果可能存在选择偏差。")
        for e in live['exclusions']:
            rid = e['run_id'] if e['run_id'] is not None else '未知'
            lines.append(f"    第 {e['line']} 行，局号 {rid}，{e['reason']}")
    lines += ['', f"两种模拟使用从 {report['first_seed']} 起的同一批种子。原版对局与模拟不逐局配对。",
              '实机连胜按连续局号统计，未核验记录会中断连胜。对局数不同，最长连胜不能直接比较。',
              '区间按独立二项抽样计算，仅反映抽样波动。模拟规则误差与动作降级均会影响对照。',
              '本报告只在实机和标准模拟均满 100 局、实机无排除或降级、两组区间分离时提示差异方向。',
              '这是保守的观察标准。反复查看或中途停测会影响统计解释，无法据此保证长期连胜。']
    return '\n'.join(lines) + '\n'


def report(folder, sim_count=10000, threads=4):
    """Refresh verified live scores and reuse matching frozen-model simulations."""
    folder = Path(folder)
    run.require(type(sim_count) is int and 1 <= sim_count <= run.PAGE and
                type(threads) is int and 1 <= threads <= 64, '模拟局数或线程数超出范围。')
    path = folder / 'model.json'
    raw = path.read_bytes()
    model = json.loads(raw)
    digest = hashlib.sha256(raw).hexdigest()
    data = _simulations(folder, model, digest, sim_count, threads)
    live = data['live'] = _live(folder / 'results.jsonl', model, digest)
    data['delta_standard'] = live['rate'] - data['standard']['rate'] if live['runs'] else None
    data['conclusive'], data['verdict'] = _verdict(live, data['standard'])
    data['updated_at'] = run.now()
    run.require(run.file_hash(path) == digest, '生成对照时模型发生变化，请核对冻结文件。')
    run.save(folder / 'summary.json', data)
    (folder / '实机对照.txt').write_text(_text(data), encoding='utf-8-sig')
    return data


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--sim-count', type=int, default=10000)
    parser.add_argument('--threads', type=int, default=4)
    args = parser.parse_args()
    print(_text(report(args.folder, args.sim_count, args.threads)))
