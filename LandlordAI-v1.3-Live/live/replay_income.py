"""核对已验收原版日志的前 90 转。只向指定目录写入三份核对报告。"""
import argparse
from collections import Counter
import csv
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
import re
import statistics
import sys
from importlib.util import module_from_spec, spec_from_file_location
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import run

# Only these two pure functions' modules are shared. In particular, never put
# v0.7 on sys.path, where it could substitute its engine or training directory.
def _helper(name):
    path=ROOT.parent/'LandlordAI-Fast-v0.7'/(name+'.py')
    run.require(path.is_file(), '缺少原有离线核对工具 '+str(path))
    spec=spec_from_file_location('_live_'+name, path)
    module=module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

boards=_helper('verify_boards')
rent=_helper('verify_rent')
DUE,windows=rent.DUE,rent.windows

REPEATS = 32
LIMIT = max(DUE)
# Same timer interpretation as diagnostics/compare.py and verify_rent.py.
# Keep the live replay portable without requiring the v0.3 source tree.
TIMER = dict(dud=33, coal=20, rabbit=10, wine=8, bar_of_soap=3, bubble=3, present=12,
             spirit=3, golem=5, mine=4, frozen_fossil=20, matryoshka_doll_1=3,
             matryoshka_doll_2=5, matryoshka_doll_3=7, matryoshka_doll_4=9)
PERIOD = dict(magpie=4, snail=4, crow=4, robin_hood=4, sloth=2, turtle=3, owl=3)
COUNTERS = set('fish_bowl egg_carton cardboard_box swear_jar piggy_bank telescope '
               'protractor sunglasses lucky_seven'.split())
SHIFT = {'coffee', 'coffee_essence', 'comfy_pillow', 'comfy_pillow_essence'}
NOTE = ('固定原版转前盘面，每转独立抽样 32 次。只沿用上一转已知且能匹配的加成。'
        '这项核对衡量单转毛收入误差，不能预测胜率或连胜。')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def fields(line):
    run.require(line.startswith('[') and line.endswith(']'), '原版数组格式异常')
    return re.split(r',\s*(?![^()]*\))', line[1:-1]) if len(line) > 2 else []


def unpack(token):
    match = re.fullmatch(r'([a-z0-9_]+)(?:\s*\((-?\d+)\))?', token)
    run.require(match, '转前符号或物品格式异常 ' + token)
    return match[1], int(match[2]) if match[2] is not None else None


def decode(name, count, active):
    age = bonus = stored = 0
    if count is None:
        if name in ('rabbit', 'wine'):
            age, bonus = 50, 2 if name == 'rabbit' else 1
    elif name in TIMER:
        offset = 5 if name == 'coal' and 'time_machine' in active else 0
        age = max(0, TIMER[name] - offset - count)
    elif name in PERIOD:
        age = max(0, PERIOD[name] - int('checkered_flag' in active) - count)
    elif name in ('gambler', 'thief'):
        age = count // (2 if name == 'gambler' else 4)
    elif name == 'light_bulb':
        stored = max(0, 5 - count)
    return name, age, bonus, stored


def layout(lines, phase):
    start = lines.index('Spin layout ' + phase + ' effects is:') + 1
    rows = [fields(line) for line in lines[start:start + 4]]
    run.require(len(rows) == 4 and all(len(row) == 5 for row in rows), '盘面缺格')
    return sum(rows, [])


def before_line(rid, turn, before, previous):
    """Only this prefix and the preceding settlement can enter the engine."""
    items = list(map(unpack, fields(before[before.index('Items before effects are:') + 1])))
    active = {name for name, _ in items}
    cells = [decode(*unpack(x), active) for x in layout(before, 'before')]
    prior = boards.carry(previous, cells)
    gear = [(name, v if name in COUNTERS and v is not None else 0) for name, v in items]
    row = dict(run=rid, turn=turn, before=cells, items=gear, prior_bonus=prior)
    return boards.line(row, True), len(prior), bool(active & SHIFT)


def number(lines, expression):
    values = [int(m[1]) for text in lines if (m := re.fullmatch(expression, text))]
    run.require(len(values) == 1, '每转现金或结算项必须唯一')
    return values[0]


def coffee_settlement(block):
    """Recognise only a repeated, identical payout and a consumed Coffee Essence.
    The second per-cell value display may differ. Keep the original settlement.
    """
    marker='Destroyed item - coffee_essence'
    label='Spin layout after effects is:'
    if block.count(marker)!=1 or block.count(label)!=2:
        return None
    offset=block.index('Items before effects are:')+1
    if 'coffee_essence' not in [unpack(x)[0] for x in fields(block[offset])]:
        return None
    first=block.index(label)
    second=block.index(label,first+1)
    used=block.index(marker)
    pair=block[second-2:second]
    if not (first<second-2<second<used and len(pair)==2 and
            re.fullmatch(r'Gained (-?\d+) coins this spin',pair[0]) and
            re.fullmatch(r'Coin total is now (-?\d+) after spinning',pair[1]) and
            block[used+1:used+3]==pair and block[second:second+5]==block[first:first+5] and
            block.count('Spin layout before effects is:')==1 and
            sum(bool(re.fullmatch(r'Gained -?\d+ coins this spin',s)) for s in block)==2 and
            sum(s.startswith('Coin total is now ') for s in block)==2 and
            not any(x.startswith(('Added ','Skipped ','Destroyed item - ','--- ')) for x in block[second:used])):
        return None
    return block[:second]+[marker]+block[used+3:]


def parse(raw, rid, turns):
    lines = [x.partition('] ')[2].strip() for x in raw.decode('utf-8-sig').splitlines()
             if '] ' in x and '] Effect -' not in x]
    run.require(lines and lines[0] == f'--- STARTING RUN #{rid} ---', '日志与局号不符')
    parts = []
    next_spin = 0
    for text in lines[1:]:
        if text in ('VICTORY', 'GAME OVER'):
            break
        if text.startswith('--- STARTING RUN'):
            raise ValueError('日志内出现其他局')
        if m := re.fullmatch(r'--- SPIN #(\d+) ---', text):
            if int(m[1])==next_spin+1 and parts:
                normalized=coffee_settlement(parts[-1])
                run.require(normalized is not None,'日志缺转，未核实咖啡精华')
                parts[-1]=normalized
                next_spin+=1
            run.require(int(m[1]) == next_spin, '日志转次不连续')
            next_spin+=1
            parts.append([])
        elif parts:
            parts[-1].append(text)
    run.require(parts and (turns is None or (type(turns) is int and turns == len(parts))),
                '记录转数与原版日志不一致')
    rows, inputs, previous = [], [], None
    for turn, block in enumerate(parts[:LIMIT], 1):
        cut = block.index('Items before effects are:') + 2
        before, after = block[:cut], block[cut:]
        line, prior, shift = before_line(rid, turn, before, previous)
        inputs.append(line)
        # The current payout, destroyed items, and end balance are labels only.
        cash = number(before, r'Currently have (-?\d+) coins')
        actual = number(after, r'Gained (-?\d+) coins this spin')
        end = number(after, r'Coin total is now (-?\d+) after spinning')
        for i, text in enumerate(after):
            if re.fullmatch(r'There are \d+ (?:destroyed )?items:', text):
                shift |= any(item.split('(')[0].strip() in SHIFT for item in fields(after[i+1]))
        rows.append(dict(run_id=rid, turn=turn, cash_before=cash, actual=actual,
                         balance=end, prior_cells=prior, possible_shift=shift))
        previous = dict(observation=dict(board=layout(after, 'after')),
                        after_events=after[after.index(f'Coin total is now {end} after spinning') + 1:])
    return rows, ''.join(inputs), len(parts)


def totals(rows):
    diffs = [r['difference'] for r in rows]
    return dict(turns=len(rows), actual=sum(r['actual'] for r in rows),
                estimated=sum(r['estimated'] for r in rows), difference=sum(diffs),
                mae=statistics.fmean(map(abs, diffs)) if rows else None,
                bias=statistics.fmean(diffs) if rows else None)


def replay(folder, record):
    rid = record['run_id']
    raw = gzip.decompress((folder / f'{rid}.log.gz').read_bytes())
    digest = sha(raw)
    run.require(record.get('log_sha', digest) == digest, '原版日志 SHA-256 不符')
    rows, payload, full = parse(raw, rid, record.get('turns'))
    predicted = list(map(float, run.engine('boards', REPEATS, stdin=payload).splitlines()))
    run.require(len(predicted) == len(rows) and all(map(math.isfinite, predicted)), '复算结果不完整')
    observations, values = [], {}
    for r, estimate in zip(rows, predicted):
        r.update(estimated=estimate, difference=estimate - r['actual'])
        observations.append((rid, r['turn'], r['cash_before'], r['balance'], r['actual'], r['possible_shift']))
        values[rid, r['turn']] = estimate, r['actual']
    due = windows(observations, values)
    for w in due:
        w['changed'] = w['observed_enough'] != w['estimated_enough']
    return rows, dict(run_id=rid, logged_turns=full, log_sha256=digest, input_sha256=sha(payload.encode()),
                      **totals(rows), rent_windows=due, changed=sum(w['changed'] for w in due),
                      possible_shift_from=next((r['turn'] for r in rows if r['possible_shift']), None))


def text_report(report):
    lines = ['20 楼实机单转核对', NOTE, '模型 SHA-256  ' + report['model_sha256'],
             '每局最多核对前 90 转。偏差为估计减实机，正数表示高估。',
             '交租时只累加本期偏差，下期从实机余额重新开始。余额含额外变动时，比较仅供参考。',
             '若咖啡或舒适枕头可能改变租期，从该转起省略租金比较。', '']
    if report['turns']:
        lines.append(f"共 {report['runs']} 局 {report['turns']} 转，实机毛收入 {report['actual']}，"
                     f"估计 {report['estimated']:.2f}，偏差 {report['difference']:+.2f}，"
                     f"每转平均绝对误差 {report['mae']:.2f}。")
        lines.append(f"共核对 {report['windows']} 期，{report['changed']} 期可支付判断改变。")
    else:
        lines.append('尚无可核对的已验收对局。')
    for r in report['sessions']:
        lines += ['', f"第 {r['run_id']} 局，核对 {r['turns']} / {r['logged_turns']} 转，"
                  f"实机 {r['actual']}，估计 {r['estimated']:.2f}，偏差 {r['difference']:+.2f}，"
                  f"每转平均绝对误差 {r['mae']:.2f}。"]
        if r['possible_shift_from']:
            lines.append(f"    第 {r['possible_shift_from']} 转起租期可能变化。")
        for w in r['rent_windows']:
            change = ('误判够付' if w['estimated_enough'] else '误判不足') if w['changed'] else '判断不变'
            lines.append(f"    第 {w['turn']} 转租金 {w['rent']}，实机余额 {w['observed_balance']}，"
                         f"估计余额 {w['estimated_balance']:.2f}，{change}" +
                         ('' if w['clean'] else '（含额外现金变动）'))
    if report['excluded']:
        lines.append('\n未计入的记录')
        lines.extend(f"    第 {x['line']} 行，局号 {x['run_id']}，{x['reason']}" for x in report['excluded'])
    return '\n'.join(lines) + '\n'


def report(folder):
    folder = Path(folder)
    model = (folder / 'model.json').read_bytes()
    digest, core = sha(model), run.file_hash(run.BIN)
    meta = json.loads(model)
    run.require(meta.get('schema')==run.SCHEMA and meta.get('engine') == core, '模型与计算核心不一致')
    path = folder / 'results.jsonl'
    records = path.read_bytes() if path.exists() else b''
    choices, excluded, sessions, turns = [], [], [], []
    for line, source in enumerate(records.decode('utf-8-sig').splitlines(), 1):
        if not source.strip():
            continue
        try:
            record = json.loads(source)
        except ValueError:
            record = None
        rid = record.get('run_id') if isinstance(record, dict) else None
        if type(rid) is not int or not 0 <= rid < 2**32:
            reason, rid = '记录损坏或局号无效', None
        elif record.get('accepted') is not True:
            reason = '未通过验收'
        elif record.get('model_sha256') != digest:
            reason = '模型哈希不匹配'
        else:
            choices.append((line, record))
            continue
        excluded.append(dict(line=line, run_id=rid, reason=reason))
    counts = Counter(r['run_id'] for _, r in choices)
    for line, record in choices:
        rid = record['run_id']
        try:
            run.require(counts[rid] == 1, '局号重复')
            rows, session = replay(folder, record)
        except (ValueError, OSError, IndexError, EOFError, zlib.error) as exc:
            excluded.append(dict(line=line, run_id=rid, reason=str(exc)))
            continue
        turns.extend(rows)
        sessions.append(session)
    rents = [w for session in sessions for w in session['rent_windows']]
    data = dict(model_sha256=digest, engine=core, results_sha256=sha(records), generation=meta.get('generation'),
                repeats=REPEATS, max_turn=LIMIT, note=NOTE, runs=len(sessions), **totals(turns),
                windows=len(rents), changed=sum(w['changed'] for w in rents),
                clean_windows=sum(w['clean'] for w in rents),
                clean_changed=sum(w['changed'] and w['clean'] for w in rents),
                sessions=sessions, excluded=excluded)
    run.require(run.file_hash(folder / 'model.json') == digest and run.file_hash(run.BIN) == core,
                '核对过程中模型或计算核心发生变化')
    csv_text = io.StringIO(newline='')
    writer = csv.writer(csv_text)
    writer.writerow(['局号', '转次', '转前余额', '实机毛收入', '估计毛收入', '偏差', '上转加成格数',
                     '实机转后余额', '本期租金', '估计交租前余额', '判断改变', '含额外现金变动'])
    by_due = {(w['run'], w['turn']): w for w in rents}
    for r in turns:
        w = by_due.get((r['run_id'], r['turn']))
        writer.writerow([r['run_id'], r['turn'], r['cash_before'], r['actual'], r['estimated'],
                         r['difference'], r['prior_cells'], r['balance']] +
                        ([w['rent'], w['estimated_balance'], int(w['changed']), 1-w['clean']] if w else ['']*4))
    (folder / '单转核对.csv').write_bytes(csv_text.getvalue().encode('utf-8-sig'))
    (folder / '单转核对.txt').write_text(text_report(data), encoding='utf-8-sig')
    run.save(folder / 'income.json', data)
    return data


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    print(text_report(report(args.folder)), end='')
