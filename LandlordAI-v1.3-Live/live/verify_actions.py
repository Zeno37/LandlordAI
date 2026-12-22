"""Recompute decisions using recorded original observations and a read-only model snapshot."""
import sys,csv,gzip,json,hashlib,tempfile
from collections import Counter
from pathlib import Path
import fast_policy
from results import run
from live_report import forecast_columns
def check(folder):
    run.require(__debug__,'必须开启核验')
    folder=Path(folder)
    model=folder/'model.json'
    run.require(run.load(model)['schema']==run.SCHEMA,'模型版本与核验器不一致')
    sha=run.file_hash(model)
    recs=[json.loads(z) for z in (folder/'results.jsonl').read_text('utf8').splitlines()]
    seen=set();lines=[];stats=[];columns=list(forecast_columns({}))
    with tempfile.TemporaryDirectory() as td:
        copy=Path(td)/'model.json';copy.write_bytes(model.read_bytes())
        for rec in recs:
            if not rec['accepted']:continue
            rid=rec['run_id']
            assert rid not in seen and rec['model_sha256']==sha and rec['mode']=='eval'
            seen.add(rid)
            saved=run.load(folder/f'{rid}.json')
            assert saved['model_sha256']==sha and saved['run_id']==rid
            log=gzip.decompress((folder/f'{rid}.log.gz').read_bytes())
            assert hashlib.sha256(log).hexdigest()==rec['log_sha']==saved['terminal']['log_sha']
            assert f'STARTING RUN #{rid} '.encode() in log[:128]
            prefix=hashlib.sha256()
            boundaries={}
            for n,z in enumerate(log.splitlines(keepends=True)):
                prefix.update(z);boundaries[prefix.hexdigest()]=n
            counter=Counter();unknown=Counter();last=-1
            packs=[];retained=set();slots=0
            for step in saved['actions']:
                a=step['action'];verb=a['type'];counter[verb]+=1
                forecast=forecast_columns(step)
                counter['probabilities']+=int(forecast['预计可付租概率']!='')
                counter['gaps']+=int(forecast['预计可付租概率']!='' and forecast['预计交租余缺']<0)
                estimates=list(forecast.values())
                if verb=='remove':
                    assert step['confirmation']=='inventory_and_cost'
                    proof=step['proof']
                    assert Counter(proof['before_symbols'])==Counter(proof['after_symbols'])+Counter([a['name']])
                    assert proof['before']-proof['cost']+int(a['name']=='jellyfish')==proof['after']
                    assert fast_policy.manage(step['management_view'],copy)==a
                    lines.append([rid,step['turn'],'manage','',verb,a['name'],'inventory_and_cost','',*estimates])
                    continue
                if verb in ('enable','disable','open'):
                    assert step['confirmation']==('opened_pack' if verb=='open' else 'switch_state')
                    v=step['management_view']
                    if verb!='open':
                        assert fast_policy.manage(v,copy)==a
                        assert set(step['proof']['before_disabled'])^{a['slot']}==set(step['proof']['after_disabled'])
                    else:assert Counter(step['proof']['before'])==Counter(step['proof']['after'])+Counter([a['name']])
                    lines.append([rid,step['turn'],'manage','',verb,a['name'],step['confirmation'],'',*estimates])
                    continue
                view=step['input']
                o=view['observation']
                slots+=len(o['offers'])
                for t,x in packs:
                    if view['turn']>t and x in (o['items'] or []):retained.add(x)
                if o['phase']=='item' and a['type']=='take' and a['name'] in (
                        'lunchbox','adoption_papers','symbol_bomb_small','symbol_bomb_big','symbol_bomb_very_big'):
                    packs.append((view['turn'],a['name']))
                assert view['run_id']==rid and view['turn']==step['turn'] and o['floor']==20
                assert a==fast_policy.choose(view,copy) and a in view['legal_actions']
                idx=boundaries[step['sha']]
                assert idx>=last
                if verb!='reroll':
                    event=step['confirmation'].encode()
                    assert any(e.partition(b'] ')[2].strip()==event for e in log.splitlines()[last+1:idx+1])
                last=idx
                names=[j['name'] for j in fast_policy.audit(view) if j['field']=='offers']
                unknown.update(names)
                lines.append([rid,view['turn'],o['phase'],'|'.join(o['offers']),verb,a.get('name',''),step['confirmation'],'|'.join(names),*estimates])
            probabilities=counter.pop('probabilities',0)
            gaps=counter.pop('gaps',0)
            stats.append(dict(run_id=rid,turns=rec['turns'],result=rec['outcome'],coins=rec.get('coins'),rent=rec.get('rent'),
                              decisions=dict(counter),unknown_offers=dict(unknown),offer_slots=slots,retained_packs=sorted(retained),
                              forecasts=probabilities,forecast_gaps=gaps,
                              matching_policy_calls=counter['take']+counter['reroll']+counter['skip']))
    with (folder/'实机决策.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow(['局号','转次','类型','原版候选','选择','对象','原版确认','未建模候选',*columns]);w.writerows(lines)
    run.save(folder/'action_check.json',dict(model_sha256=sha,runs=stats))
    print(json.dumps(stats,ensure_ascii=False))
if __name__=='__main__':
    if not __debug__:raise RuntimeError('必须开启核验')
    check(sys.argv[1])

