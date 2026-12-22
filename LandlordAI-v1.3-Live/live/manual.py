"""Read only the local save and the *matching* game log. No input injection, VM or network."""
from pathlib import Path
import os,json,time,hashlib,math,re,sys
HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
DATA=ROOT/'runs/advisor'
GAME=Path(os.environ['APPDATA'])/'Godot/app_userdata/Luck be a Landlord'
MODEL='lbal-fast-v0.8'
sys.path[:0]=[str(HERE),str(ROOT),str(ROOT.parent/'LandlordAI-VM-v0.4')]
import native,fast_policy as fp,rent_context
NAMES=json.loads((HERE/'catalog_zh.json').read_bytes())
_coverage=HERE/'未建模_v13.json'
MISSING={x['id'] for x in json.loads(_coverage.read_bytes())['条目']} if _coverage.is_file() else set()
PACKS={'lunchbox','adoption_papers','symbol_bomb_small','symbol_bomb_big','symbol_bomb_very_big','barrel_o_dwarves','booster_pack','symbol_bomb_quantum','blue_suits','red_suits','goldilocks'}
SWITCH={'piggy_bank','swear_jar','egg_carton','grave_robber','coin_on_a_string','fish_bowl','guillotine','lockpick','shedding_season'}
def cn(x):return NAMES.get(x,x)
def save(path,obj):
    path.parent.mkdir(exist_ok=True,parents=True)
    tmp=path.with_suffix('.writing')
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n','utf8')
    os.replace(tmp,path)
def add(path,obj):
    path.parent.mkdir(exist_ok=True,parents=True)
    with path.open('a',encoding='utf8') as f:f.write(json.dumps(obj,ensure_ascii=False)+'\n')
def get_model(kind='最新入选',folder=DATA):
    """Pin a verified local weight vector for one run, even if training continues."""
    if kind not in ('最新入选','起始模型'):
        raise ValueError('未知的模型来源')
    current=ROOT/'runs/main/model.json'
    using_latest=kind=='最新入选' and current.is_file()
    z=json.loads((current if using_latest else ROOT/'baselines/start.json').read_bytes())
    engine=hashlib.sha256((ROOT/'lab.exe').read_bytes()).hexdigest()
    keys=fp._catalog()[0]
    if not (z.get('schema')==MODEL and z.get('names')==keys and z.get('engine')==engine
            and len(z['best'])==len(keys)==709
            and all(type(x) in (int,float) and math.isfinite(x) and .1<=x<=2.5 for x in z['best'])
            and all(type(z[k])==int and z[k]>=0 for k in ('version','generation'))):
        raise ValueError('v0.8 模型与本地计算程序不匹配')
    digest=hashlib.sha256(json.dumps(z['best']).encode()).hexdigest()
    label='入选' if using_latest and z['generation'] else '起始'
    title=f"v1.3 网络+搜索 + v0.8 权重  ·  {label} v{z['version']}  ·  第 {z['generation']} 代"
    path=folder/'models'/f"g{z['generation']}_v{z['version']}_{digest[:12]}.json"
    if not path.exists() or json.loads(path.read_bytes())!=z:save(path,z)
    return path,title
def evaluate(v,path):
    o=v['observation'];phase=o['phase'];man=phase=='manage'
    unknown=fp.audit(v)
    if unknown:raise ValueError('未识别 '+','.join(sorted({e['name'] for e in unknown})))
    if man:
        for i,x in enumerate(o['items']):
            if x in PACKS and i not in o['disabled_slots']:
                return dict(recommended=dict(type='open',slot=i,name=x,score=None),scores=[],context={})
    data=fp.explain(v,path)
    a=data['recommended'];ref=(fp.manage if man else fp.choose)(v,path)
    if not all(a[k]==val for k,val in ref.items()):raise ValueError('双重决策校验未通过')
    return data
def read_inventory(s,records):
    current=[]
    for path,z in records.items():
        if not re.fullmatch('/root/Main/Reels/Reel[2-5]?',path):continue
        icons=z.get('icon_types',[]);states=z.get('saved_icon_data') or []
        for i,x in enumerate(icons):
            if not x or x=='empty':continue
            q=states[i] if i<len(states) and type(states[i])==dict else {}
            def val(k,lo=0):
                j=q.get(k)
                return min(999999,max(lo,int(j))) if type(j) in (float,int) else 0
            current.append((x,[val('times_displayed'),val('permanent_bonus',-999999),val('saved_value',-999999)]))
        for x in z.get('icon_types_to_be_added') or []:
            if type(x)==str and x!='empty' and re.fullmatch('[a-z0-9_]+',x):current.append((x,[0,0,0]))
    current.sort(key=lambda q:q[0])
    return [x for x,_ in current],[v for _,v in current]
def state(raw,s,m):
    if s['run_id']!=m['run_id']:return '正在同步新局'
    if m.get('native_end'):return '上局已结束，等待新局'
    if s['floor']!=20:return '请进入 20 楼'
    if s['endless_mode'] or s['modded_run']:return '等待无模组的常规对局'
    if m.get('version') not in (None,'1.2.24'):return f"游戏版本是 {m['version']}，顾问只支持 1.2.24"
    if not m['settled'] or s['spinning'] or not m['turn'] or s['symbols'] is None:return '等待本转结算'
    if not m['ok']:return '日志未完整，等待同步'
    if s['save_spin'] not in {m['turn'],m['spin'],m['spin']+1}:return '等待存档与转数同步'
    if any(s.get(k) is None for k in ('rent_amount','spins_left','times_rent_paid',
                                     'reroll_cost','removal_cost','reroll_tokens','removal_tokens','essence_tokens')):
        return '正在同步租期和代币'
    records={q['path']:q for q in map(json.loads,filter(str.strip,raw.splitlines()))}
    pop=records['/root/Main/Pop-up Sprite/Pop-up']
    emails=pop.get('emails') or []
    first=emails[0] if emails else {}
    mail=first.get('type','') if isinstance(first,dict) else str(first)
    offers=s['offers'] or []
    if mail in ('win','game_over','victory'):return '本局结束，等待新局'
    if not s['symbols']:return '等待开局'
    if s['items'] is None:return '物品栏同步中'
    syms,instances=read_inventory(s,records)
    ids=s['items']
    off=sorted(set(s.get('disabled_slots') or [])|{i for i,x in enumerate(ids) if x.endswith('_d')})
    items=[x[:-2] if x.endswith('_d') else x for x in ids]
    # The native HUD, rent check and settlement log all include the sum
    # which has not yet been transferred to queued_increase during animation.
    q=records['/root/Main/Coins'].get('queued_increase',0)
    unposted=records.get('/root/Main/Sums/Coin Sum',{}).get('value',0)
    if any(type(x) not in (int,float) or int(x)!=x for x in (s['coins'],q,unposted)):
        return '金币结算中，等待同步'
    coins=int(s['coins']+q+unposted)
    # A rent email precedes the actual payment. Never issue a shortage
    # recommendation using a balance below the same spin's settlement.
    if (mail=='rent_due' or (not offers and s['spins_left']==0)) and m.get('coins') is not None and coins<m['coins']:
        return '金币结算中，等待同步'
    hp=records.get('/root/Main/Landlord',{}).get('hp')
    hp_known=type(hp) in (float,int) and int(hp)==hp
    phase='manage'
    if mail=='rent_due' or (not offers and s['spins_left']==0):phase='rent'
    elif mail in ('add_tile','add_tile_prompt','add_item','add_item_prompt') or (not mail and offers):
        if pop.get('hex_of_emptiness_trigger') and not offers:return '空虚诅咒生效，按游戏提示跳过'
        if not offers:return '等待候选写入'
        if len(offers)>47:return '候选数量超出支持范围'
        _,ns,ne,db=fp._catalog()
        kinds={('symbol' if db[x]<ns else 'item' if db[x]<ne else 'essence') if x in db else 'unknown' for x in offers}
        if len(kinds)!=1 or 'unknown' in kinds:return '候选类别未确认，请自行判断'
        phase=kinds.pop()
        if mail and (phase=='symbol')!=mail.startswith('add_tile'):return '候选更新中'
    elif mail:return '请先处理游戏中的信件'
    elif not s['spins_left']:return '等待下一期租金'
    acts=[]
    if phase in ('symbol','item','essence'):
        acts=[dict(type='take',slot=i,name=x) for i,x in enumerate(offers)]
        if not (phase=='symbol' and pop.get('hex_of_hoarding_trigger') and pop.get('symbols_to_choose_from',3)>0):acts.append(dict(type='skip'))
        if phase=='symbol' and not pop.get('hex_of_emptiness_trigger') and s['reroll_tokens']>=s['reroll_cost']:acts.append(dict(type='reroll'))
    else:offers=[]
    o={k:s[k] for k in ['floor','reroll_tokens','reroll_cost','removal_tokens','removal_cost','spins_left','rent_amount','essence_tokens']}
    o.update(coins=coins,phase=phase,recent_gross=m['recent_gross'],items=items,disabled_slots=off,disabled_items=[items[i] for i in off],
        offers=offers,symbols=syms,instances=instances,paid=s['times_rent_paid'],hp=int(hp) if hp_known else 1500,hp_known=hp_known,
        post=rent_context.post_rent(s['times_rent_paid'],s['spins_left'],m['turn']),use_packs=True,redraw=0,
        switch_locked=rent_context.switch_locked(records),boss=bool(s.get('doing_boss_fight')) or s['times_rent_paid']>=12)
    o['switch_slots']=[] if o['switch_locked'] else [i for i,x in enumerate(items) if x in SWITCH]
    return dict(run_id=s['run_id'],run_timestamp=s['run_timestamp'],turn=m['turn'],observation=o,legal_actions=acts)


class Feed:
    def __init__(self,game=GAME,folder=DATA):
        self.game=game
        self.folder=folder
        self.kind='最新入选'
        self.model,self.title=get_model(self.kind,folder)
        self.key=self.view=self.last_sig=self.shown=None
        self.redraw=0
        self.memo=None
    def poll(self,force=False):
        try:info=self._poll(force)
        except Exception:
            self.shown=None
            self.last_sig=None
            raise
        if isinstance(info,str):
            self.shown=None
            self.last_sig=None
        return info
    def _poll(self,force=False):
        savefile=self.game/'LBAL.save'
        if not savefile.exists():return '请打开原版游戏，进入 20 楼'
        raw=savefile.read_text('utf-8-sig')
        s=native.read_save(raw)
        if not s.get('ok') or s.get('run_timestamp') is None:return '等待游戏写入存档'
        log=self.game/'run_logs'/(str(s['run_timestamp'])+'.log')
        if not log.exists():return '等待本局日志，开始后请转动一次'
        st=log.stat()
        stamp=(log.name,st.st_size,st.st_mtime_ns)
        sig=(hashlib.sha256(raw.encode()).hexdigest(),stamp,self.kind)
        if sig==self.last_sig and not force:return None
        if self.memo and self.memo[0]==stamp:
            m=self.memo[1]
        else:
            m=native.parse(log.read_bytes())
            self.memo=(stamp,m)
        v=state(raw,s,m)
        if isinstance(v,str):
            self.last_sig=sig;self.shown=None
            return v
        key=(v['run_timestamp'],v['run_id'],self.kind)
        if self.key!=key:
            self.model,self.title=get_model(self.kind,self.folder)
            self.view=None;self.key=key;self.redraw=0
        o=v['observation'];prev=self.view
        o['post']=rent_context.post_rent(o['paid'],o['spins_left'],v['turn'],prev)
        if prev and v['turn']==prev['turn'] and o['phase']=='symbol':
            before=prev['observation']
            if before['phase']=='manage' or (before['phase']=='symbol' and
                    before['offers']!=o['offers'] and before['reroll_tokens']==o['reroll_tokens']):
                o['post']=False
        if prev and prev['turn']==v['turn'] and prev['observation']['phase']==o['phase']=='symbol':
            before=prev['observation']
            delta=before['reroll_tokens']-o['reroll_tokens']
            if delta>0 and delta==before['reroll_cost']:self.redraw+=1
            elif before['offers']!=o['offers']:self.redraw=0
        else:self.redraw=0
        o['redraw']=self.redraw
        if v==prev and self.shown is not None and not force:
            self.last_sig=sig
            return None
        if o['phase']=='rent':
            a='rent' if o['coins']>=o['rent_amount'] else 'short'
            obj=dict(recommended=dict(type=a,name='',slot=-1,score=None),scores=[],context={})
        else:obj=evaluate(v,self.model)
        after=log.stat()
        if raw!=savefile.read_text('utf-8-sig') or (after.st_size,after.st_mtime_ns)!=stamp[1:]:return '局面更新中'
        rec=dict(at=time.strftime('%Y-%m-%d %H:%M:%S'),model=self.model.name,view=v,**obj)
        if self.shown is None or prev!=v:
            add(self.folder/'建议.jsonl',rec)
        self.shown=rec
        self.view=v;self.last_sig=sig
        return rec

def action(a,howmany=3):
    t=a['type'];x=cn(a.get('name',''))
    if t=='take':
        i=a['slot']
        where=(['左','中','右'][i] if howmany==3 else f'第 {i+1} 项')
        return where+'  ·  '+x
    return {'skip':'跳过','reroll':'重投','remove':'移除  ·  '+x,'enable':'开启  ·  '+x,
            'disable':'关闭  ·  '+x,'open':'使用  ·  '+x,'pass':'保留现状，转动','rent':'支付租金','short':'交租前检查可兑现物品'}.get(t,t)
def hint(o,a):
    x=a.get('name');t=a['type']
    if t=='remove':
        extra={'sand_dollar':'沙钱移除可得 10 金','jellyfish':'水母返还 1 枚移除币','pufferfish':'河豚返还 1 枚重投币'}.get(x,'按名称核对库存后再移除')
        return f"消耗 {o['removal_cost']} 枚。"+extra
    if t=='short':return '留意存钱罐、脏话罐等物品。以游戏显示为准。'
    if t=='open':return '按名称点击使用这个物品（AI 按拿到就用来计算），有候选出现时再看建议。'
    if t=='reroll':return f"本次消耗 {o['reroll_cost']} 枚重投代币，等待新候选后再选。"
    if t in ('enable','disable'):return '操作前请核对物品名称和当前开关状态。'
    if MISSING.intersection(o['offers']):return '部分特殊效果尚未完整建模，请核对游戏说明。'
    if o['phase']=='manage' and o.get('switch_locked'):return '房东条款生效，当前不能切换物品。'
    if o['phase']=='manage':return '如已操作，请等下一次存档刷新'
    if o['phase']=='rent':return '交租后留意下一组候选'
    return '按名称核对候选。策略分仅用于比较当前选择。'


