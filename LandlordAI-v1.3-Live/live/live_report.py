"""Generate an offline review from completed 20F trials. Usage: python -B live_report.py DIRECTORY"""
from collections import Counter, defaultdict
import csv
from datetime import datetime
import hashlib
from html import escape
import json
from pathlib import Path
import sys

NAMES = json.loads(Path(__file__).with_name('catalog_zh.json').read_bytes())
PHASE = {'symbol':'符号', 'item':'物品', 'essence':'精华', 'manage':'管理'}
ACTION = {'take':'拿取', 'reroll':'重投', 'skip':'跳过', 'remove':'移除',
          'enable':'开启', 'disable':'关闭', 'open':'开包'}
MANAGE = {'remove', 'enable', 'disable', 'open'}
REASON = {'dice':'赌徒和骰子搭配','rescue':'本期即时收入','cash':'代币或移除收益',
          'coffee':'额外转数','slow':'收益延迟','crowding':'上盘机会减少'}
ISSUES = {'target_unconfirmed':'目标名称未确认', 'button_missing':'未找到移除按钮',
          'panel_absent':'移除面板未出现', 'unresolved':'点击后结果未证实',
          'item_unconfirmed':'物品名称未确认', 'item_unresolved':'物品操作结果未证实'}
CSV = '实机全程.csv'
HTML = '实机复盘.html'


def check(ok, why):
    if not ok:
        raise ValueError(why)


def read_lines(path):
    for line in path.read_text('utf-8-sig').splitlines():
        if line.strip():
            yield json.loads(line)


def e(value):
    return escape(str(value), quote=True)


def name(x):
    return NAMES.get(x, x)


def seq(xs):
    return '、'.join(name(x) + (f' × {n}' if n > 1 else '') for x,n in Counter(xs).items())


def canon(items):
    return [x.removesuffix('_d') for x in items]

def forecast_columns(step):
    """Render the recorded estimate, never one recomputed using later observations."""
    f=step.get('forecast')
    rating=step.get('rating') or {}
    columns={'收入样本转数':'','预估剩余转数':'','预计每转净收入':'','预计交租余缺':'',
             '预计可付租概率':'','房东战':'','预估状态':step.get('forecast_note',''),
             '实际动作策略分':rating.get('score',''),'期望修正分':rating.get('ev_bonus',''),
             '修正依据':REASON.get(rating.get('reason'),''),'预计动作增量金币':''}
    if not f:return columns
    n,days=f['samples'],f['days']
    prob=f.get('prob')
    columns.update(收入样本转数=n,预估剩余转数=days,房东战=int(f['boss']))
    if f['boss'] or days<=0 or days>12 or n<4 or not f.get('ready',True):
        columns.update(预估状态=('房东战未估算' if f['boss'] else '本期已到期' if days<=0
                            else '样本不足' if n<4 else '暂不估算'))
        return columns
    columns.update(预计每转净收入=round(f['net'],2),预计交租余缺=round(f['margin'],2))
    if type(rating.get('cash_ev')) in (float,int):
        columns.update(预计动作增量金币=round(rating['cash_ev'],2))
    if type(prob) in (float,int) and 0<=prob<=1:
        columns.update(预计可付租概率=round(prob,6),预估状态='可用')
    else:
        columns.update(预估状态='无可用概率')
    return columns


def forecast_html(row):
    if not row['预估状态']:return ''
    if row['预计交租余缺']=='':
        return '<small>'+e(row['预估状态'])+'</small>'
    margin,prob=row['预计交租余缺'],row['预计可付租概率']
    label='余' if margin>=0 else '差'
    tone='ok' if margin>=0 else 'lost'
    chance=f'可付租 {prob:.1%}' if prob!='' else e(row['预估状态'])
    return (f'<small class="{tone}">预计{label} {abs(margin):.1f} 金</small>'
            f'<small>{chance}</small>')


def attempts(game, events):
    """One entry per fallback or unmatched management request. Never count it as a paid action."""
    covers = Counter()
    extra = []
    for q in game['actions']:
        a = q['action']
        covers[q['turn'], a['type'], a.get('name','')] += 1
    failures = Counter()
    for f in game.get('fallbacks', []):
        a = f.get('detail')
        if isinstance(a, dict) and a.get('type') in MANAGE:
            key = (f['turn'], a['type'], a['name'])
            failures[key] += 1
            msg = f['reason']
            for code, label in ISSUES.items():
                msg = msg.replace(code, label)
            extra.append((*key, '未执行', msg))
        else:
            detail = ''
            if isinstance(a, list):
                detail = '、'.join(f"{v.get('field','')} {name(v.get('name',''))}" for v in a if isinstance(v,dict))
            extra.append((f['turn'], 'fallback', '', '降级记录', (f['reason']+' '+detail).strip()))
    requested = Counter()
    issues = defaultdict(list)
    for v in events:
        event = v['event']
        act = v.get('action') or 'remove'
        target = v.get('target', v.get('name',''))
        if isinstance(act, dict):
            target = act.get('name',target)
            act = act['type']
        key = (v['turn'], act, target)
        if event == 'request':
            requested[key] += 1
        if event in ISSUES:
            issues[key].append(event)
    for key, reasons in issues.items():
        for code in reasons:
            if failures[key] and code not in ('unresolved','item_unresolved'):
                failures[key] -= 1
                continue
            extra.append((*key, '待核实' if 'unresolved' in code else '未执行', ISSUES[code]))
    covers.update((n,k,x) for n,k,x,_,_ in extra)
    for key in (requested - covers).elements():
        extra.append((*key, '待核实', '管理日志有请求，缺少对应结果'))
    return extra


def operation(q, row):
    """Check saved before/after evidence, without assuming the next turn is an immediate snapshot."""
    a, p = q['action'], q.get('proof') or {}
    k, x, slot = a['type'], a['name'], a.get('slot')
    confirm = q.get('confirmation')
    if not p:
        return '缺少快照', '仅有动作记录，无法复核前后变化'
    if k == 'remove':
        pre, post = p.get('before_symbols'), p.get('after_symbols')
        b, t, cost = p.get('before'), p.get('after'), p.get('cost')
        if not (isinstance(pre, list) and isinstance(post, list) and
                all(type(v) is int for v in (b,t,cost))):
            return '缺少快照', '移除币或库存快照不完整'
        refund = int(x == 'jellyfish')
        paid = b >= cost > 0 and b - cost + refund == t
        changed = x not in ('empty','dud') and Counter(pre) == Counter(post) + Counter([x])
        row.update(移除币=b, 移除后代币=t, 消耗=cost, 应返还=refund, 净扣减=b-t,
                   决策前符号=seq(pre), 移除后符号=seq(post), 前库存数=len(pre), 后库存数=len(post),
                   目标原数=pre.count(x), 目标余数=post.count(x),
                   扣币核对='通过' if paid else '异常', 库存核对='通过' if changed else '异常')
        summary = (f'移除币 {b} → {t}，消耗 {cost}' + (f'，应返还 {refund}' if refund else '') +
                   f'，净扣 {b-t}。库存 {len(pre)} → {len(post)}，{name(x)} {pre.count(x)} → {post.count(x)}。')
        ok = paid and changed and confirm == 'inventory_and_cost'
    else:
        if not (isinstance(p.get('before'),list) and isinstance(p.get('after'),list)):
            return '缺少快照', '物品快照不完整'
        pre, post = canon(p['before']), canon(p['after'])
        row.update(决策前物品=seq(pre), 操作后物品=seq(post))
        valid = type(slot) is int and 0 <= slot < len(pre) and pre[slot] == x
        if k == 'open':
            ok = valid and confirm == 'opened_pack' and Counter(pre) == Counter(post) + Counter([x])
            summary = f'物品数 {len(pre)} → {len(post)}'
        else:
            off, new = set(p.get('before_disabled',[])), set(p.get('after_disabled',[]))
            ok = (valid and confirm == 'switch_state' and pre == post and off ^ new == {slot}
                  and (slot in new) == (k == 'disable'))
            summary = ('关' if slot in off else '开') + ' → ' + ('关' if slot in new else '开')
            row['开关变化'] = summary
    return ('核对通过' if ok else '核对异常'), summary


def episode(folder, rid, r, game, events, index):
    win = r['outcome'] == 'VICTORY'
    verdict = '胜利' if win else '欠租'
    uncovered = {(v['turn'], el['name']) for v in game.get('fallbacks',[]) if isinstance(v.get('detail'),list)
                 for el in v['detail'] if isinstance(el,dict) and el.get('field') == 'offers'}
    counts = Counter()
    rows, table, removals = [], [], []
    entries = [(q['turn'],i,q,None) for i,q in enumerate(game['actions'],1)]
    for n,k,x,status,message in attempts(game,events):
        entries.append((n,'',{'action':{'type':k,'name':x}},(status,message)))
    for n,i,q,extra in sorted(entries, key=lambda v:v[0]):
        a = q['action']
        v = q.get('input') or q.get('management_view') or {}
        o = v.get('observation') or {}
        k, x, pos = a['type'], a.get('name',''), a.get('slot')
        check((o.get('floor')==20 and v['run_id']==rid and v['turn']==n) or
              (not o and (extra or k in MANAGE)), f'#{rid} 第 {n} 转的楼层或菜单输入不符')
        picks = o.get('offers') or []
        if k == 'take':
            check(0 <= pos < len(picks) and picks[pos] == x, f'#{rid} 第 {n} 转的选择与槽位不符')
        unknown = [s for s in picks if s not in NAMES or (n,s) in uncovered]
        action = (ACTION.get(k,'')+' '+name(x)).strip()
        phase = PHASE.get(o.get('phase','manage'),o.get('phase')) + (' · 重投后' if o.get('redraw') else '')
        if k == 'fallback':
            phase = '降级'
        row = {'局号':rid, '顺序':i, '转数':n, '类型':phase, '决策前金币':o.get('coins',''),
               '目标租金':o.get('rent_amount',''), '余转':o.get('spins_left',''),
               '候选':'、'.join(map(name,picks)), '实际动作':action if not extra else '',
               '未确认或未执行的请求':action if extra else '', '状态':'', '说明':'',
               '拿取位置':pos+1 if k=='take' else '', '未覆盖候选':' | '.join(unknown),
               '重投币':o.get('reroll_tokens',''), '移除币':o.get('removal_tokens',''),
               '移除后代币':'', '消耗':'', '应返还':'', '净扣减':'', '扣币核对':'', '库存核对':'',
               '前库存数':'', '后库存数':'', '目标原数':'', '目标余数':'', '精华币':o.get('essence_tokens',''),
               '决策前符号':seq(o.get('symbols') or []), '移除后符号':'',
               '决策前物品':seq(o.get('items') or []), '操作后物品':'', '开关变化':'',
               '原版候选ID':' | '.join(picks), '目标ID':x,
               '点击确认':q.get('confirmation',''), '结局':verdict}
        row.update(forecast_columns(q))
        has_probability=row['预计可付租概率']!=''
        gap=has_probability and row['预计交租余缺']<0
        counts['probabilities']+=int(has_probability)
        counts['gaps']+=int(gap)
        if extra:
            status,message = extra
            counts[status] += 1
        elif k in MANAGE:
            status,message = operation(q,row)
            counts[k] += 1
            if k=='remove' and status=='核对通过':
                counts['checked'] += 1
                counts['net'] += row['净扣减']
        else:
            status,message = '已记录',''
            counts[k] += 1
            counts['menus'] += bool(picks)
            counts['partial'] += bool(unknown)
            counts['blind'] += bool(picks) and len(picks)==len(unknown)
            counts['slots'] += len(picks)
            counts['holes'] += len(unknown)
        row.update(状态=status,说明=message)
        rows.append(row)
        warn = status not in ('已记录','核对通过')
        counts['warnings'] += warn
        ridx = f'r{rid}-{i}' if i else f'r{rid}-note{len(rows)}'
        choices = []
        for h,u in enumerate(picks):
            cls = 'chosen' if k=='take' and h==pos else 'unk' if u in unknown else ''
            choices.append(f'<span class="{cls}" title="{e(u)}">{e(name(u))}'+(' ＊' if u in unknown else '')+'</span>')
        detail = [f'{key}　{e(row[key])}' for key in ('收入样本转数','预计每转净收入','预计交租余缺',
                  '预计动作增量金币','实际动作策略分','期望修正分','修正依据','决策前符号','移除后符号','决策前物品','操作后物品',
                  '重投币','移除币','精华币','原版候选ID','目标ID','点击确认','扣币核对','库存核对') if row[key] != '']
        cd = ''.join(choices) + e(message)
        if detail:
            cd += '<details><summary>查看预估、库存与记录</summary>'+'<br>'.join(detail)+'</details>'
        funds = f'{o["coins"]} / {o.get("rent_amount","—")}<small>余 {o.get("spins_left","—")} 转</small>' if 'coins' in o else '—'
        funds += forecast_html(row)
        marker = 'lost' if warn else 'ok'
        if k == 'remove':
            removals.append(f'<li><a href="#{ridx}">第 {n} 转 · {e(name(x))}</a>　<b class="{marker}">{status}</b>　{e(message)}</li>')
        order = f'#{i}' if i else '附注'
        table.append(f'<tr id="{ridx}" data-kind="{e(k)}" data-gap="{int(gap)}" data-unknown="{int(bool(unknown))}" data-warn="{int(warn)}">'
                     f'<td>{n}<small>{order}</small></td><td>{e(phase)}</td><td>{funds}</td><td>{cd}</td>'
                     f'<td><b class="{marker}">{e(action)}</b><small class="{marker}">{status}</small></td></tr>')
    counts['fb'] = len(game.get('fallbacks',[]))
    title = f'第 {index} 局 · {verdict} · {r["turns"]} 转'
    delta = datetime.fromisoformat(r['completed']) - datetime.fromisoformat(r['started'])
    mins, secs = divmod(int(delta.total_seconds()),60)
    result = '击败房东' if win else f'{r["coins"]} / {r["rent"]} 金，差 {r["rent"]-r["coins"]} 金'
    screen = f'<a href="{rid}.png">结局截图</a>' if (folder/f'{rid}.png').is_file() else ''
    section = f'''<section id="g{rid}"><h2>第 {index} 局　#{rid}　<span class="{"ok" if win else "lost"}">{verdict}</span>　{r['turns']} 转　{result}</h2>
    <p>{e(r["started"])} 至 {e(r["completed"])}，记录跨度 {mins} 分 {secs} 秒　{screen}　<a href="{rid}.json">原始决策</a></p>
    <p>拿取 {counts["take"]}　跳过 {counts["skip"]}　重投 {counts["reroll"]}　开包 {counts["open"]}　开启 {counts["enable"]}　关闭 {counts["disable"]}</p>
    <p>{counts["menus"]} 组候选中有 {counts["partial"]} 组未全部覆盖，其中 {counts["blind"]} 组完全未覆盖。降级日志 {counts["fb"]} 条，管理请求未执行 {counts["未执行"]} 次，结果待核实 {counts["待核实"]} 次。</p>
    <h3>移除记录 {counts["remove"]} 次，核对通过 {counts["checked"]} 次，已核实净扣 {counts["net"]} 枚移除币</h3>
    <ul>{''.join(removals)}</ul><div class="scroll"><table><thead><tr><th>转数</th><th>类型</th><th>金币 / 租金</th><th>原版候选及库存</th><th>动作与状态</th></tr></thead><tbody>{''.join(table)}</tbody></table></div></section>'''
    return title,section,counts,rows

STYLE = """*{box-sizing:border-box}body{background:#f5f3eb;color:#173933;font:15px/1.65 "Microsoft YaHei",sans-serif;margin:0}main{max-width:1110px;margin:auto;padding:20px 12px 80px}header,section{border-radius:14px;padding:20px;margin:12px 0;background:white}header{background:#103d35;color:white}h1,h2,p{margin:6px 0}h1{font-size:27px}h2{font-size:20px}header a{color:#ffdfa2}a,summary{color:#076050;cursor:pointer;text-underline-offset:3px}nav{position:sticky;top:0;background:#f5f3eb;padding:8px;display:flex;gap:12px;flex-wrap:wrap;align-items:center;z-index:1}select,input{font:inherit;padding:4px 8px;border-radius:6px;border:1px solid #bdcec6}input{width:160px}section{scroll-margin-top:84px}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;min-width:765px;text-align:left}th,td{padding:9px;border-bottom:1px solid #e1eae5;vertical-align:top}th{background:#eff4ef}td:nth-child(4){width:53%;overflow-wrap:anywhere}td span{display:inline-block;padding:3px 7px;margin:2px;background:#eff3f1;border-radius:6px}.chosen{background:#0e624c;color:white}.unk{color:#914518;background:#fff0ce}small{display:block}summary,small,details{font-size:13px}.ok,b{color:#0c664f}.lost{color:#aa411d}.note{padding:10px;background:#ffefcf;border-radius:8px;white-space:pre-wrap}tr:target{background:#fff4dc}@media(max-width:700px){section{padding:10px;scroll-margin-top:150px}nav{font-size:13px}h1{font-size:22px}h2{font-size:17px}}tr[data-kind=remove]{background:#f4f9f6}tr[data-warn="1"]{background:#fff5e4}tr:target{outline:2px solid #cb822d;outline-offset:-2px}tr{scroll-margin-top:105px}h3{font-size:16px;margin-bottom:4px}ul{padding-left:20px;margin-top:6px}li{margin:3px 0}nav{z-index:2}td:nth-child(3){white-space:nowrap}td:last-child{min-width:120px}details{line-height:1.9}"""

def report(folder):
    folder = Path(folder).resolve(strict=True)
    records = list(read_lines(folder/'results.jsonl'))
    check(records and len({r['run_id'] for r in records}) == len(records), '需要已完成、局号不重复的结局记录')
    digest = hashlib.sha256((folder/'model.json').read_bytes()).hexdigest()
    model = json.loads((folder/'model.json').read_bytes())
    check(model.get('schema')=='lbal-fast-v0.8','请用对应版本生成复盘。')
    notes = folder/'外部备注.txt'
    note = e(notes.read_text('utf-8-sig').strip()) if notes.is_file() else ''
    management = defaultdict(list)
    if (folder/'management.jsonl').is_file():
        for event in read_lines(folder/'management.jsonl'):
            management[event['run_id']].append(event)
    nav, stories, rows, totals = [], [], [], Counter()
    for i,r in enumerate(records,1):
        rid = int(r['run_id'])
        d = json.loads((folder/f'{rid}.json').read_bytes())
        check(r['outcome'] in ('VICTORY','GAME OVER') and r['accepted'] and r['mode']=='eval', f'#{rid} 结局待核实')
        check(d['run_id']==rid and d['model_sha256']==r['model_sha256']==digest, f'#{rid} 局号或模型不符')
        check(len(d['actions'])==r['actions'] and d['terminal']['log_sha']==r['log_sha'], f'#{rid} 动作数或日志摘要不符')
        check(d['terminal']['coins']==r['coins'] and d['terminal']['rent']==r['rent'], f'#{rid} 钱数不符')
        title,section,counts,data = episode(folder,rid,r,d,management[rid],i)
        nav.append(f'<option value="g{rid}">{title}</option>')
        stories.append(section)
        rows.extend(data)
        totals.update(counts)
    check(rows, '缺少对局动作')
    with (folder/CSV).open('w',encoding='utf-8-sig',newline='') as f:
        out = csv.DictWriter(f,fieldnames=list(rows[0]))
        out.writeheader()
        out.writerows(rows)
    won = sum(r['outcome']=='VICTORY' for r in records)
    page = f'''<!doctype html><html lang="zh-CN"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>原版 20 楼 · 实机复盘</title><style>{STYLE}</style></head><body><main>
<header>幸运房东　/　原版 20 楼　/　{e(model.get('schema','').removeprefix('lbal-fast-'))}　第 {model["generation"]} 代 · v{model["version"]}<h1>{len(records)} 局实机复盘　{won} 胜 {len(records)-won} 负</h1>
<p>{sum(x["turns"] for x in records)} 转 · {totals["menus"]} 组菜单 · {totals["slots"]} 个候选位置中有 {totals["holes"]} 个未覆盖。</p>
<p>{totals["probabilities"]} 条动作记录有可付租概率估计，其中 {totals["gaps"]} 条预计到期会缺金。</p>
<p>记录移除 {totals["remove"]} 次，其中 {totals["checked"]} 次通过库存与扣币核对，合计净扣 {totals["net"]} 枚。降级日志 {totals["fb"]} 条，管理请求未执行 {totals["未执行"]} 次，结果待核实 {totals["待核实"]} 次。</p>
<p><a href="{CSV}" download>下载实机全程 CSV</a></p></header>
<p>预估只用决策前可见的信息，余缺按预计余额减去本期租金计算。收入样本不足 4 转或进入房东战后不显示预估。付租概率只反映本期交租能力，无法据此判断通关概率。同一转内可能有多条记录。展开行可查看部分动作的预期增量，实际到账以原版结算为准。策略分和期望修正分只用于比较动作优先级。</p>
<p>深绿色标出拿取项，＊表示候选名称未覆盖。展开可看原始 ID 和库存。金额取自决策前，时长含暂停。附注按转数归组，同转附注列在动作之后，不计入动作次数。未执行的管理请求可能同时记入降级日志。净扣只统计前后快照核对通过的移除。</p>
{('<p class="note"><b>外部备注</b><br>'+note+'</p>') if note else ''}
<nav><select aria-label="跳转到对局" id="jump"><option value="">跳转到对局</option>{''.join(nav)}</select>
<select aria-label="过滤动作" id="kind"><option value="">全部记录</option><option value="gap">预计交租不足</option><option value="warn">降级、失败与待核对</option><option value="unknown">候选未覆盖</option>{''.join(f'<option value="{k}">{a}</option>' for k,a in ACTION.items())}</select>
<input aria-label="查找名称" placeholder="中文名称或英文 ID"><small id="amount"></small></nav>
{''.join(stories)}</main>'''
    page += '''<script>
const sel=document.getElementById("kind"),q=document.querySelector("input"),rs=Array.from(document.querySelectorAll("tbody tr"));
function filter(){let n=0;for(const r of rs){const matched=["unknown","warn","gap"].includes(sel.value)?r.dataset[sel.value]==="1":!sel.value||r.dataset.kind===sel.value;r.hidden=!(matched&&r.textContent.toLowerCase().includes(q.value.trim().toLowerCase()));if(!r.hidden)n++}document.getElementById("amount").textContent=n+" 条记录"}
document.getElementById("jump").onchange=function(){if(this.value)document.getElementById(this.value).scrollIntoView();this.value=""};
for(const a of document.querySelectorAll("li a"))a.onclick=function(){sel.value=q.value="";filter();const r=document.getElementById(this.hash.slice(1));const d=r.querySelector("details");if(d)d.open=true};
sel.onchange=q.oninput=filter;filter()
</script></body></html>'''
    (folder/HTML).write_text(page,'utf-8')
    print(folder/HTML, folder/CSV, f'{len(records)} 局，{len(rows)} 条记录', sep='\n')


if __name__ == '__main__':
    if len(sys.argv)!=2:
        raise SystemExit('用法　python -B live_report.py 对局目录')
    report(sys.argv[1])
