"""Evaluate one frozen v0.8 policy on a dedicated, already provisioned original-game VM.
No training updates. The attached checkpoint is for this evaluation only."""
from pathlib import Path
import sys, time, os, json, argparse, gzip, hashlib, re, math
from collections import Counter
HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
VMROOT=ROOT.parent/'LandlordAI-VM-v0.4'
sys.path.insert(0,str(VMROOT))
import player, runtime as r, policy, inventory, native, bridge, machine
import fast_policy, results, ops7, interface7, rent_context
import run
from runtime import require, Pause,digest

def append(path,entry):
    with path.open('a',encoding='utf8') as f:f.write(json.dumps(entry,ensure_ascii=False)+'\n')
def textlog(msg):
    print(r.now(),msg,flush=True)
    with (FOLDER/'trial.log').open('a',encoding='utf8') as f:f.write(r.now()+' '+msg+'\n')
def deliberate_tap(x,y):
    # Give Wine an extra frame to update the hover target before the button event.
    bridge.move(x,y)
    time.sleep(.10)
    bridge.click(x,y)
    time.sleep(.045)
    bridge.move(23,574)
def evidence(d):
    return dict(log_id=d['log_id'],log_bytes=len(d['log']),log_sha=digest(d['log'].encode()))
def allowed(d,s):
    return (s['ok'] and s['floor']==20 and s['endless_mode'] is False and s['modded_run'] is False
            and str(s['run_timestamp'])==d['log_id'] and d['status']=='Game')
def matches_spin(text,v,s):
    # Extra turns can advance the original spin index without another payout.
    m=native.parse(text)
    return (m['ok'] and m['settled'] and not m['native_end'] and
            m['run_id']==v['run_id']==s['run_id'] and m['turn']==v['turn'] and
            s['save_spin']==m['spin']+1 and m['turn']<=s['save_spin']<=m['turn']+m['duplicates'])
def displayed(d):
    return {x['path']:x for x in map(json.loads,d['save'].splitlines()) if 'path' in x}
def extra(v,d,s):
    o=v['observation']
    rec=displayed(d)
    hp=rec.get('/root/Main/Landlord',{}).get('hp')
    o.update(paid=s['times_rent_paid'],hp=hp if type(hp)==int else 1500,essence_tokens=s['essence_tokens'],
             post=rent_context.post_rent(s['times_rent_paid'],s['spins_left'],v['turn']),
             switch_locked=rent_context.switch_locked(rec))
    pop=rec.get('/root/Main/Pop-up Sprite/Pop-up',{})
    ops7.add_state(o,d,s)
    o['use_packs']=True
    if pop.get('hex_of_hoarding_trigger') and o.get('phase')=='symbol':
        v['legal_actions']=[a for a in v['legal_actions'] if a['type']!='skip']
    return v
def core_info(s,m):
    return dict(run_id=s['run_id'],floor=s['floor'],turn=m['turn'],coins=m.get('coins'),
                rent_amount=s['rent_amount'],spins_left=s['spins_left'])
def show(target,obj):r.put(target,obj)

def assessment(view,action,model):
    """Optional pre-action telemetry. It must never select or replace an action."""
    if action['type']=='open':
        return {}
    try:
        detail=fast_policy.explain(view,model)
        rec=detail['recommended']
        if any(rec.get(k)!=v for k,v in action.items()):
            return dict(forecast=None,forecast_note='解释动作与实际策略不一致')
        src=detail['context']['forecast']
        f={k:src[k] for k in ('samples','days','boss')}
        if not (type(f['samples']) is int and 0<=f['samples']<=8 and type(f['days']) is int
                and type(f['boss']) is bool):
            raise ValueError('invalid estimate')
        ready=(not f['boss'] and 1<=f['days']<=12 and f['samples']>=4 and src.get('ready',True))
        if ready:
            values={k:src[k] for k in ('net','margin','prob')}
            if not all(type(x) in (int,float) and math.isfinite(x) for x in values.values()) or not 0<=values['prob']<=1:
                raise ValueError('invalid payment forecast')
            f.update(ready=True,**values)
        else:
            f.update(ready=False,net=None,margin=None,prob=None)
        score={k:rec[k] for k in ('score','ev_bonus','reason','cash_ev') if k in rec}
        json.dumps(score,allow_nan=False)
        return dict(forecast=f,rating=score)
    except Exception:
        return dict(forecast=None,forecast_note='本次预估不可用')

class Trial:
    def __init__(self,n):
        self.file=FOLDER/'model.json'
        run.init()
        self.model=run.snapshot(self.file)
        self.hash=digest(self.file.read_bytes())
        self.records=FOLDER/'results.jsonl'
        self.ck=FOLDER/'pending.json'
        self.n=n
        self.done=list(map(json.loads,self.records.read_text('utf8').splitlines())) if self.records.exists() else []
        self.p=None
        self.s=dict(state='running',stage='原版 20 楼',mode='eval',requested=n,completed=len(self.done),
                    wins=0,losses=0,streak=0,best=0,offers=[],decision='',note='',rejected=0)
        for z in self.done:
            require(z['model_sha256']==self.hash,'模型不一致')
            self.tally(z)
        self.game=run.load(self.ck) if self.ck.exists() else None
        if self.game:
            require(self.game['model_sha256']==self.hash,'上次评估使用了另一份模型')
            if any(a['run_id']==self.game['run_id'] for a in self.done):
                self.ck.unlink();self.game=None
        self.pending=self.game.get('pending') if self.game else None
        self.decision_stamp=None
    def tally(self,z):
        won=z['outcome']=='VICTORY'
        self.s['wins' if won else 'losses']+=1
        self.s['streak']=self.s['streak']+1 if won else 0
        self.s['best']=max(self.s['best'],self.s['streak'])
    def update(self,**kw):
        self.s.update(kw,updated_at=r.now())
        self.s['note']=self.s.get('note') or f"v1.3 网络+搜索 · 冻结权重 {self.model['version']} · 仅评估"
        show(FOLDER/'status.json',self.s)
        show(r.STAT,self.s)
    def open_game(self,d,s,m):
        if not self.game:
            require(m['turn']==1 and m['settled'] and m['run_id']==s['run_id'],'必须从一局的第一个选择开始')
            require(not any(z['run_id']==s['run_id'] for z in self.done),'重复局号')
            self.game=dict(run_id=s['run_id'],log_id=d['log_id'],model_sha256=self.hash,
                           version=self.model['version'],mode='eval',fallbacks=[],actions=[],started=r.now())
            self.save(d['log'])
        require(self.game['run_id']==s['run_id']==m['run_id'] and self.game['log_id']==d['log_id'],'局号变化')
        self.p=self
    def attach(self,d):
        require(self.game and self.game['log_id']==d['log_id'],'未绑定实机对局')
        self.d=d;self.sav=ops7.current_save(d['save'])
    def fallback(self,turn,why,detail):
        self.game['fallbacks'].append(dict(turn=turn,reason=why,detail=detail))
    def assessment(self,view,action):
        return assessment(view,action,self.file)
    def choose(self,view):
        require(digest(self.file.read_bytes())==self.hash,'冻结模型被修改')
        v=extra(json.loads(json.dumps(view)),self.d,self.sav)
        tr=self.game['actions']
        v['observation']['post']=rent_context.shop_context(v,tr)
        v['observation']['redraw']=0
        for row in reversed(tr):
            if row['turn']==v['turn'] and row['action']['type']=='reroll':v['observation']['redraw']+=1
            else:break
        unknown=fast_policy.audit(v)
        if v['observation'].get('switch_state_inferred') and not self.game.get('switch_note'):
            self.fallback(v['turn'],'原版存档无独立开关字段，按整局未切换及物品名推断',True)
            self.game['switch_note']=True
        if unknown:self.fallback(v['turn'],'模型未覆盖的可见名称',unknown)
        a=fast_policy.choose(v,self.file)
        require(a in v['legal_actions'] and a in view['legal_actions'],'模型选择不在合法动作中')
        self.pending=dict(action=a,view=view,input=v,**evidence(self.d),**self.assessment(v,a))
        return a
    def confirm(self,action,**kwargs):
        require(self.pending and self.pending['action']==action and kwargs['verified'],'待核实动作不符')
        v=self.pending['input']
        event=dict(turn=v['turn'],action=action,input=v,confirmation=kwargs.get('event','reroll'),
                   sha=digest(kwargs['after_log'].encode()),before_sha256=kwargs.get('before_sha256'))
        for key in ('forecast','forecast_note','rating'):
            if key in self.pending:event[key]=self.pending[key]
        self.game['actions'].append(event)
        self.pending=None
    def save(self,text):
        self.game['pending']=self.pending
        self.game['log_prefix']=[len(text),digest(text.encode())]
        show(self.ck,self.game)
    def recover(self,d):
        size,sha=self.game['log_prefix']
        text=d['log']
        require(len(text)>=size and digest(text[:size].encode())==sha,'暂停后日志不连续')
        if self.pending and len(text)>size:
            a=self.pending['action']
            proof=native.verify(text[:size],text,self.pending['view'],a,allow_automatic=True)
            if proof.get('reason')=='ambiguous_settlement' and a['type'] in ('take','skip'):
                v=self.pending['view'];o=v['observation'];s=ops7.current_save(d['save'])
                pre=native.parse(text[:size])
                expected,_=native._expected(v,a)
                # Coffee Essence can repeat the same settlement before offering
                # two extra spins. Never count a second payout or a second turn.
                block=text[:size].rsplit('--- SPIN #',1)[-1].splitlines()[1:]
                lines=[z.partition('] ')[2] for z in block if z.partition('] ')[2].startswith((
                    'Gained ','Coin total is now ','Destroyed item - ','Added ','Skipped ','--- '))]
                # Reels may add a symbol (e.g. Bar of Soap) before the initial payout.
                lines=lines[next((i for i,z in enumerate(lines) if native.GAIN.fullmatch(z) and ' coins ' in z),len(lines)):]
                if (pre['ok'] and pre['settled'] and pre['duplicate'] and not pre['events'] and
                    not pre['native_end'] and len(lines)==5 and lines[:2]==lines[-2:] and
                    lines[2]=='Destroyed item - coffee_essence' and lines[0].startswith('Gained ') and
                    lines[1].startswith('Coin total is now ') and o['phase']=='symbol' and
                    s['run_id']==v['run_id']==pre['run_id'] and v['turn']==pre['turn'] and
                    s['save_spin']==pre['spin']+2 and s['spins_left']==o['spins_left']==2 and
                    allowed(d,s) and not s['offers'] and a in v['legal_actions'] and expected and
                    native.tail(text[:size],text)==[expected] and Counter(s['items'])==Counter(o['items']) and
                    Counter(s['symbols'])==Counter(o['symbols']+([a['name']] if a['type']=='take' else []))):
                    proof=dict(verified=True,event=expected)
                    textlog('咖啡精华重复结算行只计一次，已核对后续选择事件和库存')
            # Some versions flush the pack-consumption event on the first
            # action taken in its menu, including a reroll with no log entry.
            if a['type']=='reroll' and self.game['actions']:
                prev=self.game['actions'][-1];v=self.pending['view'];o=v['observation'];s=ops7.current_save(d['save'])
                pack=prev['action'].get('name')
                if (prev.get('confirmation')=='opened_pack' and pack in ops7.PACKS and
                    prev['turn']==v['turn'] and matches_spin(text,v,s) and allowed(d,s)
                    and native.tail(text[:size],text)==['Destroyed item - '+pack] and a in v['legal_actions']
                    and o['phase']=='symbol' and s['offers'] and s['offers']!=o['offers']
                    and o['reroll_cost']>0 and s['reroll_tokens']==o['reroll_tokens']-o['reroll_cost']
                    and Counter(o['symbols'])==Counter(s['symbols']) and Counter(o['items'])==Counter(s['items'])):
                    proof=dict(verified=True,event='reroll')
                    textlog('已核对延迟的开包记录、重投费用和新候选 '+pack)
            if proof.get('reason')=='not_a_single_event' and a['type'] in ('take','skip'):
                v=self.pending['view'];o=v['observation'];s=ops7.current_save(d['save'])
                added=native.tail(text[:size],text)
                prev=self.game['actions'][-1] if self.game['actions'] else {}
                last=prev.get('action',{})
                # Bag of Holding Essence offers a fresh item menu after a skip.
                # The original game logs consumption before the actual skip.
                if (o['phase']=='item' and a['type']=='skip' and
                    added==['Destroyed item - bag_of_holding_essence','Skipped items'] and
                    matches_spin(text,v,s) and allowed(d,s) and
                    s['offers'] and s['offers']!=o['offers'] and player.prompt(d)[:1]==['add_item'] and
                    Counter(o['items'])==Counter(s['items']+['bag_of_holding_essence']) and
                    Counter(s['symbols'])==Counter(o['symbols'])):
                    proof=native.verify(text[:text.index('\n',size)+1],text,v,a)
                    if proof['verified']:textlog('已核实物品跳过、精华消耗和新物品候选')
                if (last.get('type')=='open' and last['name'] in ops7.PACKS and
                    prev.get('confirmation')=='opened_pack' and prev['turn']==v['turn'] and
                    o['phase']=='symbol' and added and len(added)==2 and
                    added[0]=='Destroyed item - '+last['name'] and
                    matches_spin(text,v,s) and allowed(d,s) and
                    Counter(s['items'])==Counter(o['items'])==Counter(prev['proof']['after']) and
                    Counter(s['symbols'])==Counter(o['symbols']+([a['name']] if a['type']=='take' else []))):
                    proof=native.verify(text[:text.index('\n',size)+1],text,v,a,allow_automatic=True)
                    if proof['verified']:textlog('已核实延迟写入的开包日志及随后选择')
                if (a['type']=='take' and o['phase']=='symbol' and added and len(added)==2 and
                    re.fullmatch(r'Destroyed item - [a-z0-9_]+_essence',added[1]) and
                    matches_spin(text,v,s) and allowed(d,s)):
                    spent=added[1].partition(' - ')[2]
                    # Verify the original addition at its exact boundary and independently
                    # reconcile the one following automatic essence consumption.
                    boundary=text.rsplit('\n',2)[0]+'\n'
                    one=native.verify(text[:size],boundary,v,a)
                    if (one['verified'] and spent in o['items'] and
                        Counter(o['items'])==Counter(s['items']+[spent]) and
                        Counter(o['symbols']+[a['name']])==Counter(s['symbols'])):
                        proof=one
                        textlog('已核实符号新增及紧随其后的精华消耗 '+spent)
            if proof.get('reason')=='possible_automatic_effect' and a.get('name')=='lucky_seven':
                v=self.pending['view'];o=v['observation'];s=ops7.current_save(d['save'])
                pre=native.parse(text[:size]); event='Added item: lucky_seven'
                # It can appear as a regular item offer as well as an automatic reward.
                # Accept only the explicit menu slot, exact one-event delta and inventory change.
                if (o['phase']=='item' and a['type']=='take' and a in v['legal_actions'] and
                    o['offers'].count('lucky_seven')==1 and o['offers'][a['slot']]=='lucky_seven' and
                    pre['settled'] and pre['ok'] and pre['run_id']==v['run_id']==s['run_id'] and
                    pre['turn']==v['turn'] and matches_spin(text,v,s) and allowed(d,s) and not s['offers'] and
                    native.tail(text[:size],text)==[event] and
                    Counter(s['items'])==Counter(o['items']+['lucky_seven']) and
                    Counter(s['symbols'])==Counter(o['symbols'])):
                    proof=dict(verified=True,event=event)
                    textlog('已核对幸运七候选、单条新增日志及库存变化。')
            require(proof['verified'],'暂停后上一次选择尚未证实')
            self.confirm(a,after_log=text,verified=True,event=proof['event'])
            self.save(text)
    def finish(self,d,s,m,raw):
        require(self.game and not self.pending and m['settled'] and m['ok'] and allowed(d,s),'结局或日志不完整')
        outcome=m['native_end']
        if not outcome:
            outcome=policy._loss_screen(d,d['log'],m['run_id'],m['spin'],m['coins'])
        require(outcome in ('VICTORY','GAME OVER') and s['run_id']==self.game['run_id'],'需核对原版结局')
        require(self.game['actions'] and self.game['actions'][0]['turn']==1,'首转未记录')
        require(self.hash==digest(self.file.read_bytes()),'模型有变化')
        base=FOLDER/str(s['run_id'])
        base.with_suffix('.log.gz').write_bytes(gzip.compress(d['log'].encode(),mtime=0))
        base.with_suffix('.png').write_bytes(raw)
        self.game['terminal']=dict(**evidence(d),screen_text=d['clip'],prompts=player.prompt(d),coins=m['coins'],rent=s['rent_amount'])
        show(base.with_suffix('.json'),self.game)
        result={k:self.game[k] for k in ('run_id','model_sha256','version','mode','started','fallbacks')}
        result.update(accepted=True,outcome=outcome,turns=m['turn'],completed=r.now(),coins=m['coins'],rent=s['rent_amount'],
                      actions=len(self.game['actions']),reason='原版日志' if m['native_end'] else '原版失败邮件、画面与余额匹配',
                      log_sha=digest(d['log'].encode()))
        append(self.records,result)
        self.done.append(result);self.tally(result)
        self.ck.unlink(missing_ok=True)
        self.game=self.pending=self.p=None
        self.update(completed=len(self.done),stage='核实结局',offers=[],decision='')
        textlog(f"已核实原版第 {s['run_id']} 局，{outcome}，共 {m['turn']} 转。")
        results.report(FOLDER)
    def manage(self,d,s,m,im):
        if not self.game or not (s['items'] or s['removal_tokens']):return False
        self.attach(d)
        v=player.view_for(d,s,m,'manage')
        o=v['observation'];o['offers']=[];v['legal_actions']=[]
        extra(v,d,s)
        earlier=[x['action'] for x in self.game['actions'] if x['turn']==m['turn']]
        visited={a.get('name') for a in earlier if a['type'] in ('disable','enable')}
        # Reject a repeated switch of a slot whose state did not change.
        for ev in self.game.get('fallbacks',[]):
            info=ev.get('detail')
            if ev['turn']==m['turn'] and isinstance(info,dict) and info.get('type') in ('enable','disable'):
                visited.add(info.get('name'))
        o['switch_slots']=[] if o['switch_locked'] else [
            i for i,x in enumerate(o['items']) if x in ops7.SWITCHABLE and x not in visited]
        o['blocked_removals']=[]
        for i,x in enumerate(o['items']):
            if x in ops7.PACKS and i not in o['disabled_slots']:
                a=dict(type='open',name=x,slot=i)
                if ops7.operate_item(self,v,a,d,s,m,FOLDER,allowed,textlog):return True
                self.fallback(m['turn'],'主动包位置未确认',a)
        for _ in range(6):
            a=fast_policy.manage(v,self.file)
            if a['type']=='pass':return False
            if a['type']=='remove' and s['removal_tokens']>=s['removal_cost']:
                why=ops7.try_remove(self,v,a,d,s,m,im,FOLDER,allowed,textlog)
                if why=='ok':return True
                self.fallback(m['turn'],'移除未执行 '+why,a)
                self.save(d['log'])
                if why!='target_unconfirmed':return False
                o['blocked_removals'].append(a['name'])
                im=player.picture()[1]
            elif a['type'] in ('enable','disable'):
                if ops7.operate_item(self,v,a,d,s,m,FOLDER,allowed,textlog):return True
                self.fallback(m['turn'],'开关未确认',a)
                o['switch_slots'].remove(a['slot'])
                self.save(d['log'])
            else:return False
        return False
    def play(self):
        stalled=0
        tag=None
        started=False
        recovered=False
        for i in range(1150):
            r.stop_requested()
            raw,im=player.picture()
            d=bridge.state()
            s=ops7.current_save(d['save']); screen=player.classify(im)
            # Original log rotates at spin 1, after the opening email.
            opening=(s['ok'] and not self.game and d['status']=='Game' and s['save_spin']==0 and
                     s['floor']==20 and s['endless_mode'] is False and s['modded_run'] is False and
                     s['spins_left']==5 and s['rent_amount']==25 and s['times_rent_paid']==0 and
                     s['coins']==1 and s['symbols']==sorted('cat cherry coin dud dud dud flower pearl'.split()) and
                     player.prompt(d) in ([],['intro']) and not s['offers'])
            if not s['ok'] or not (opening or allowed(d,s)):
                stalled+=1
                require(stalled<32,'原版 20 楼或存档时间戳未核实')
                time.sleep(.24);continue
            m=native.parse(d['log'])
            if opening:m=dict(m,turn=0,native_end=None,settled=False,coins=1)
            self.s.update(core_info(s,m))
            if screen in ('board','offers'):
                shown=player.money(d,s)
                if shown is not None:self.s['coins']=shown
            prompt=player.prompt(d)
            loss=screen=='email' and prompt[:1]==['game_over']
            if self.game and m['run_id']==self.game['run_id']:
                self.open_game(d,s,m)
                if not recovered:
                    self.recover(d);recovered=True
                if loss or m['native_end']:
                    self.finish(d,s,m,raw)
                    return
            if not self.game and not opening and m['native_end']=='VICTORY':
                raise Pause('原版停留在胜利邮件。请从主菜单新开 20 楼，留在开局邮件，再用 14 继续本批。')
            if loss and not self.game and not started:
                require(player.orange_button(im.getpixel((596,558))),'需要核对原版重新开始位置')
                self.update(stage='重新开始 20 楼')
                player.tap(642,577);started=True;time.sleep(1.2);continue
            if self.pending and screen!='offers':raise Pause('选择仍待核实')
            if (prompt==['removal_token_prompt'] and self.game and screen=='other' and
                im.getpixel((1210,75))==(255,0,0) and 'select a symbol to remove' in d['clip'].lower()):
                # With more than one token this panel stays open after a confirmed removal.
                player.tap(1210,75)
                time.sleep(.38)
                tag=None;stalled+=1
                require(stalled<=5,'移除面板仍未关闭')
                continue
            if (screen=='other' and prompt[:1]==['add_tile_prompt'] and not s['offers'] and
                (s.get('symbols_to_choose_from') or 0)>3 and m['settled'] and self.game and
                s['run_id']==m['run_id']):
                interface7.large_symbol_menu(self,d,s,m,im,raw)
                stalled=0;tag=None;continue
            if screen=='offers' and s['offers'] and m['settled'] and s['run_id']==m['run_id']:
                self.open_game(d,s,m)
                try:interface7.act(self,d,s,m,im,raw)
                except Pause as exc:
                    if any(why in str(exc) for why in ('not_a_single_event','possible_automatic_effect','ambiguous_settlement')):
                        time.sleep(.28)
                        self.recover(bridge.state())
                        require(not self.pending,'操作仍未核实')
                        stalled=0;tag=None;continue
                    if 'no_change' not in str(exc):raise
                    time.sleep(.4)
                    raw,im=player.picture();d=bridge.state()
                    self.recover(d)
                    if self.pending:
                        require(player.classify(im)=='offers','需确认候选')
                        interface7.act(self,d,ops7.current_save(d['save']),native.parse(d['log']),im,raw)
                stalled=0;tag=None
                continue
            if screen in ('email','popup') and prompt[:1]==['rent_due'] and self.game and not stalled:
                if ops7.rent_reply(self,d,s,m,im,FOLDER,allowed,textlog):
                    time.sleep(.25);continue
            if (screen=='popup' and prompt==['fine_print'] and self.game and not s['offers'] and
                'New Email' in d['clip'] and 'fine print of your lease' in d['clip'] and not stalled):
                # In a long notice the confirmation button can be below the viewport.
                bridge.move(635,550);time.sleep(.16);bridge.key('Down');time.sleep(.45)
                check=bridge.state();current=ops7.current_save(check['save'])
                require(allowed(check,current) and check['log']==d['log'] and
                        current['run_id']==self.game['run_id']==s['run_id'] and not current['offers'] and
                        player.prompt(check)==['fine_print'] and check['clip'].strip()=='Confirm',
                        '长条款邮件未找到确认按钮')
                bridge.key('Return');time.sleep(.55);stalled+=1;continue
            if screen=='email' and not s.get('offers') and not loss and (
                    'New Email' in d['clip'] or d['clip'].strip() in ('Pay Rent','Confirm') or
                    prompt[:1] in (['intro'],['rent_increase'],['pay_rent'],['rent_due'],['hex_of_emptiness_trigger'])):
                self.update(stage='确认原版邮件')
                player.tap(644,634);time.sleep(.35)
                stalled=0;continue
            if screen=='board' and not s['spinning'] and not s.get('offers') and not prompt and s['spins_left']>0:
                key=(s['run_id'],s['save_spin'])
                if tag!=key or stalled in (5,12):
                    require(self.game or not m['turn'],'不得接管中途对局')
                    if tag!=key and self.manage(d,s,m,im):continue
                    tag=key
                    self.update(stage='旋转',offers=[],decision='')
                    player.tap(647,683)
                    time.sleep(.46);stalled+=1;continue
            stalled+=1
            if stalled in (2,7):bridge.move(22+stalled,574)
            require(stalled<26,f"需核实界面 {screen} {prompt} {s.get('offers')} {d['clip'][:160]}")
            time.sleep(.17)
        raise Pause('超过单局界面等待上限')

def main():
    global FOLDER
    parser=argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    parser.add_argument('--games',type=int,default=3,help='本批累计评估局数')
    args=parser.parse_args()
    FOLDER=args.folder.resolve()
    require(1<=args.games<=200,'请指定 1–200 局')
    require(FOLDER.parent==(ROOT/'runs/real').resolve(),'实测必须使用 v0.8 runs/real 下的独立冻结目录。')
    require(not r.CHECK.exists(),'上一局 v0.4 尚未完成，避免混入成绩。')
    r.acquire()
    player.log=textlog
    player.tap=deliberate_tap
    interface7.log=textlog
    interface7.tap=deliberate_tap
    t=Trial(args.games)
    results.report(FOLDER)
    try:
        with run.prevent_idle_sleep(True):
            machine.ready()
            while len(t.done)<args.games:
                t.play()
            t.update(state='complete',stage='实机评估完成')
    except (Exception,KeyboardInterrupt) as e:
        t.update(state='stopped',stage='实机评估暂停',note=str(e))
        textlog('暂停 '+str(e))
        try:(FOLDER/'last_screen.png').write_bytes(bridge.image())
        except Exception:pass
        raise
if __name__=='__main__':main()

