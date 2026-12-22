"""Score historical visible information. Reference outcomes are attached only after scoring."""
import json,sys,csv,subprocess,hashlib,statistics,math,collections
from pathlib import Path
R=Path(__file__).resolve().parent
T=R.parent/'LandlordAI-Fast-v0.7'
src=T/'runs/analysis/v21_244-253'
sys.path.insert(0,str(R/'live'))
import fast_policy as fp,rent_context
def read(p):return json.loads(p.read_bytes())
def short(a):return a.get('name') or a['type']
def main():
    model=R/'baselines/start.json'
    assert read(src/'model.json')['best']==read(model)['best']
    inputs=[];meta=[]
    for rec in map(json.loads,(src/'results.jsonl').read_bytes().splitlines()):
        rid=rec['run_id'];g=read(src/f'{rid}.json')
        assert g['model_sha256']==rec['model_sha256']==hashlib.sha256((src/'model.json').read_bytes()).hexdigest()
        history=[]
        for a in g['actions']:
            view=a.get('input') or a.get('management_view')
            if view and a['action']['type']!='open':
                o=view['observation'];man=o['phase']=='manage'
                if not man:o['post']=rent_context.shop_context(view,history)
                payload,ls,bad=fp._decide(view,model,man,encode_only=True)
                assert not bad
                inputs.append(payload)
                meta.append((rid,a['turn'],a['action'],o))
            history.append(a)
    def stream(name):
        return subprocess.run([str(R/'live'/name),'--stream'],input=''.join(inputs),
          text=True,capture_output=True,check=True,timeout=90).stdout.splitlines()
    actual=stream('fast_policy.exe')
    explanations=stream('advisor_score.exe')
    assert len(explanations)==len(actual)==len(inputs)
    # Reference windows strictly from actual unaided LBAL balances, cut off if payments moved.
    windows={}
    for bucket in ('g006644_v0021','g006644_v0021_b'):
        for game in read(T/'runs/real'/bucket/'income.json')['sessions']:
            for rent in game['rent_windows']:
                windows[game['run_id'],rent['turn'],rent['rent']]=rent
    assessed=set();vals=[];log=[];display=[];changed=0;menu=0;examples={}
    for line,out,(rid,t,old,o) in zip(explanations,actual,meta,strict=True):
        d=json.loads(line);best=d['recommended'];fo=d['context']['forecast']
        assert out==best['type']+' '+str(best['slot']), (rid,t,old,out,best)
        assert max(row['score'] for row in d['scores'])==best['score']
        assert 0<=fo['prob']<=1 and math.isfinite(fo['net']) and math.isfinite(fo['margin'])
        if fo['ready']:assert not fo['boss'] and fo['days']>0 and fo['samples']>=4
        if o['phase']!='manage':menu+=1
        switched=best['type']!=old['type'] or best['slot']!=old.get('slot',-1)
        changed+=int(switched)
        k=(rid,t+o['spins_left'],o['rent_amount'])
        target=windows.get(k)
        if fo['ready'] and target and (rid,t) not in assessed and o['phase']=='symbol':
            assessed.add((rid,t))
            last=o['recent_gross'][-8:];pace=(sum(last)-max(last))/(len(last)-1)-1
            pred=o['rent_amount']+fo['margin'];simple=o['coins']+o['spins_left']*pace
            got=target['observed_balance']
            vals.append((rid,t,fo['days'],got,pred,simple,fo['prob'],target['observed_enough']))
        if (rid,t) in ((252,43),(252,44),(249,90)):
            examples.setdefault(f'{rid}.{t}',[]).append(dict(original=old,advice=best,context=fo))
        rows=d['scores']
        if o['phase']=='manage':rows=sorted(rows,key=lambda r:-r['score'])[:6]
        display.append(dict(id=rid,t=t,phase=o['phase'],coins=o['coins'],rent=o['rent_amount'],hp=o['hp'],
            old=short(old),best=short(best),changed=switched,f=fo,opts=rows,
            recent=o['recent_gross'][-8:],n=len(o['symbols']),roll=o['reroll_tokens'],remove=o['removal_tokens']))
        log.append([rid,t,o['phase'],o['coins'],o['rent_amount'],fo['days'],short(old),short(best),int(switched),
            round(fo['net'],2) if fo['ready'] or fo['cash_only'] else '',
            round(fo['margin'],2) if fo['ready'] or fo['cash_only'] else '',
            round(fo['prob'],3) if fo['ready'] else '',round(best['ev_bonus'],3),best['reason']])
    def table(name,header,rows):
        with (R/'validation'/name).open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.writer(f);w.writerow(header);w.writerows(rows)
    table('十局同盘重算.csv','局号 转数 阶段 金币 租金 剩余转数 当时选择 新建议 改变 每转净得估算 预计余缺 交租概率 期望调整分 原因'.split(),log)
    table('交租预测误差.csv','局号 转数 剩余转数 实际到期余额 新模型预测 简单估算 预估交租概率 实际够租'.split(),vals)
    def metrics(v):
        mean=statistics.fmean
        return dict(n=len(v),mae=mean(abs(x[4]-x[3])for x in v),simple_mae=mean(abs(x[5]-x[3])for x in v),
                    bias=mean(x[4]-x[3]for x in v),brier=mean((x[6]-x[7])**2 for x in v),success=sum(x[7] for x in v))
    m=dict(actions=len(log),menus=menu,changed=changed,first_symbol_per_turn=metrics(vals),
           final=metrics([x for x in vals if x[2]==1]),by_run={str(k):metrics([x for x in vals if x[0]==k])for k in sorted({x[0]for x in vals})})
    print({k:v for k,v in m.items()if k!='by_run'})
    (R/'validation/replay.json').write_text(json.dumps(dict(**m,examples=examples),indent=2),'utf8')
    (R/'validation/replay_display.json').write_text(json.dumps(display,separators=(',',':')),'utf8')
    viewer=(R/'validation/viewer.template.html').read_text('utf8')
    (R/'期望计算器复盘.html').write_text(viewer.replace('__DATA__',json.dumps(display,separators=(',',':'))).replace(
        '__NAMES__',json.dumps(read(R/'live/catalog_zh.json'),ensure_ascii=False)),'utf8')
if __name__=='__main__':
    if not __debug__:raise RuntimeError('enable assertions')
    main()
