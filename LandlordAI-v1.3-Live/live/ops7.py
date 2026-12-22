"""Verified item and inventory operations on the dedicated 1280x720 guest."""
from collections import Counter
import json,re,time
from pathlib import Path
import bridge,native,player,inventory
from runtime import require,stop_requested,digest,Pause

BLACK=(0,0,0)
DARK=(34,34,34)
def button(im):
    # The token strip moves with token counts, padding and active buttons.
    if im.size!=(1280,720) or player.classify(im)!='board':return None
    pix=im.load();regions=[]
    for y in range(700,708):
        x=885
        while x<1140:
            if pix[x,y]!=BLACK:x+=1;continue
            a=x
            while x<1140 and pix[x,y]==BLACK:x+=1
            if not 53<=x-a<=110:continue
            inside=[j for j in range(a,x) if pix[j,y+5]==DARK]
            if len(inside)>=18 and inside[-1]-inside[0]>=40:
                regions.append(((a+x)//2, min(715,y+9)))
    if regions and max(z[0] for z in regions)-min(z[0] for z in regions)<=3:return regions[0]
    return None

def canonical(s):
    ids=s.get('items') or []
    off=set(s.get('disabled_slots') or [])
    return [v[:-2] if v.endswith('_d') else v for v in ids],sorted(off|{i for i,t in enumerate(ids) if t.endswith('_d')})

def add_state(o,d,s):
    if s['items'] is not None:
        o['items'],o['disabled_slots']=canonical(s)
        o['disabled_items']=[o['items'][i] for i in o['disabled_slots']]
    obs=[]
    for z in map(json.loads,d['save'].splitlines()):
        if not re.fullmatch(r'/root/Main/Reels/Reel[2-5]?',z['path']): continue
        seq,info=z.get('icon_types',[]),z.get('saved_icon_data',[])
        if len(seq)!=len(info):return
        for x,j in zip(seq,info):
            if x=='empty':continue
            if type(j)!=dict:return
            def field(k,lo=0):
                v=j.get(k,0)
                return max(lo,min(999999,int(v))) if isinstance(v,(int,float)) else 0
            obs.append((x,[field('times_displayed'),field('permanent_bonus',-999999),field('saved_value',-999999)]))
    obs.extend((x,[0,0,0]) for x in s.get('queued_held',[]))
    obs.sort(key=lambda v:v[0])
    if [x for x,_ in obs]==o['symbols']:o['instances']=[k for x,k in obs]

def panel(im):
    return im.getpixel((1210,75))==(255,0,0) and player.classify(im)!='board'
def check_same(s,next_s):
    return next_s.get('ok') and all(s.get(k)==next_s.get(k) for k in
        ('run_id','run_timestamp','floor','save_spin','spins_left','removal_tokens','removal_cost','symbols','items')) and not next_s['offers'] and not next_s['spinning']
def debug(folder,rid,turn,kind,body):
    with (folder/'management.jsonl').open('a',encoding='utf8') as f:
        f.write(json.dumps(dict(run_id=rid,turn=turn,event=kind,**body),ensure_ascii=False)+'\n')
def clean(txt):
    return inventory._clean(txt).replace("'",'')
def match(txt,target):
    if not txt.strip():return False
    if inventory.hover_matches(txt,target):return True
    if target in ('dud','empty'):return False
    name=clean(inventory._name(target))
    # A stand-alone multiplier or bonus may separate the name from the rarity.
    # Keep the complete title and require its first line to match.
    norm=clean(re.sub(r'(?im)^[ \t]*(?:[0-9]+(?:\.[0-9]+)?[x×]|[+][0-9]+|[0-9]{1,3})[ \t]*\r?\n(?:[ \t]*\r?\n)*(?=(?:very rare|rare|uncommon|common|special)\b)','',txt,count=1))
    return bool(re.match(r'^(?:[1-9]\d* )?'+re.escape(name)+r' (?:very rare|rare|uncommon|common|special)\b',norm))

def target_grid(header,target,bag):
    # Use order to predict the most likely group, then verify the hovered name.
    body=clean(header)
    key=re.search(r'select a symbol to remove.*?symbols\s*\(\s*(\d+)\s*\)\s*:\s*(.*?)(?:\s+items\s*\(|$)',body)
    if not key or int(key[1])<len(bag) or target not in bag:return []
    parts=re.split(r'\s+(?=\d)',key[2].strip())
    out=[]
    for ix,entry in enumerate(parts):
        if re.sub(r'^\d+\s*','',entry).strip()==clean(inventory._name(target)):
            out.append(ix)
    # More than one copy of a growing symbol can have a different persistent value.
    if len(out)>1:return []
    if not out and len(parts)>45:return []
    first=inventory.locate(header,target,bag)
    guess=out[:]
    if first:guess.insert(0,(first[0]-80)//64)
    if not guess:
        # A label may not be one of the English aliases. Do not guess a click.
        return []
    g=guess[0];res=[]
    if g<18:res.append((80+64*g,182))
    else:
        for width in (18,19,17):
            x=80+64*(g%width)
            for h in (64,48,56,52,44,40):res.append((x,182+h*(g//width)))
    return list(dict.fromkeys(res))
def paid_delta(s,u,target):
    # Jellyfish refunds one token on removal.
    return s['removal_tokens']-s['removal_cost']+int(target=='jellyfish')==u['removal_tokens']

def try_remove(trial,v,a,d,s,m,im,folder,allowed,log):
    target=a['name'];rid=m['run_id'];turn=m['turn']
    require(s['removal_cost']>0 and s['removal_tokens']>=s['removal_cost'] and target in s['symbols'] and
            target not in ('dud','empty') and not s['offers'] and not s['spinning'],'移除条件改变')
    def note(kind,**kv):debug(folder,rid,turn,kind,dict(target=target,**kv))
    pos=button(im)
    if not pos:
        # With no unique button, use the native hotkey. Verify the panel before any action.
        if player.classify(im)!='board':return 'button_missing'
        note('hotkey_fallback');pos=None
    trial.update(stage='核对移除目标',decision='移除 '+target,offers=[])
    if pos:bridge.move(*pos);time.sleep(.13)
    confirm=bridge.clip()
    if 'removal token' not in clean(confirm):
        time.sleep(.20);confirm=bridge.clip()
    live=bridge.state()
    if not check_same(s,current_save(live['save'])) or live['log']!=d['log']:raise Pause('打开移除前状态变化')
    note('open',button=pos,tooltip=confirm[:100],tokens=s['removal_tokens'],
         before_symbols=s['symbols'],cost=s['removal_cost'],cash_before=player.money(d,s))
    if pos:player.tap(*pos)
    else:bridge.key('x')
    header=''
    for _ in range(12):
        time.sleep(.09);pic=player.picture()[1];header=bridge.clip()
        if panel(pic) and 'select a symbol to remove' in header.lower():break
    if player.classify(pic)=='board':return 'panel_absent'
    require(panel(pic) and 'select a symbol to remove' in header.lower(),'移除面板未核实')
    def close():
        if panel(player.picture()[1]):
            player.tap(1210,75)
            for _ in range(10):
                time.sleep(.09)
                if player.classify(player.picture()[1])=='board':return
            raise Pause('移除面板未关闭')
    points=target_grid(header,target,s['symbols'])
    pt=None;tip=''
    for point in points:
        bridge.move(*point);time.sleep(.16)
        tip=bridge.clip()
        if not match(tip,target):
            time.sleep(.12);tip=bridge.clip()
        if match(tip,target):pt=point;break
    if pt is None:
        note('target_unconfirmed',header=header[:1400],points=points,tooltip=tip[:150])
        close();return 'target_unconfirmed'
    stop_requested()
    current=bridge.state()
    before=current_save(current['save'])
    require(current['log']==d['log'] and allowed(current,before) and check_same(s,before)
            and match(current['clip'],target) and panel(player.picture()[1]),'移除前目标或存档变化')
    # Exactly one click. Never retry any action once submitted without verifying the result.
    bridge.click(*pt);bridge.move(23,574)
    want=Counter(s['symbols']);want[target]-=1
    for _ in range(22):
        time.sleep(.12);post=bridge.state();u=current_save(post['save'])
        if (allowed(post,u) and u['run_id']==rid and u['save_spin']==s['save_spin'] and
                Counter(u.get('symbols') or [])==want and paid_delta(s,u,target)):break
    else:
        note('unresolved',point=pt,tooltip=tip[:120],before=s['removal_tokens'],after=u.get('removal_tokens'),
             before_symbols=s['symbols'],after_symbols=u.get('symbols'),before_spin=s['save_spin'],
             after_spin=u.get('save_spin'),cost=s['removal_cost'])
        raise Pause('点击后移除结果未完全证实，停止重复操作 '+target)
    # Record special cash effects separately. Other items can pay on removal too.
    # A delayed balance must never be used as a reason to submit a second click.
    cash_before=player.money(d,s)
    cash_after=player.money(post,u)
    if target=='sand_dollar' and cash_before is not None:
        for _ in range(6):
            if cash_after is not None and cash_after>=cash_before+10:break
            time.sleep(.12)
            snap=bridge.state();updated=current_save(snap['save'])
            if not (allowed(snap,updated) and check_same(u,updated) and snap['log']==post['log']):break
            cash_after=player.money(snap,updated)
    delta=None if cash_before is None or cash_after is None else cash_after-cash_before
    proof=dict(button=pos,point=pt,tooltip=tip[:125],before=s['removal_tokens'],after=u['removal_tokens'],
               cash_before=cash_before,cash_after=cash_after,cash_delta=delta,
               cost=s['removal_cost'],before_symbols=s['symbols'],after_symbols=u['symbols'])
    trial.game['actions'].append(dict(turn=turn,action=a,confirmation='inventory_and_cost',
                                   management_view=v,proof=proof,**trial.assessment(v,a)))
    trial.save(post['log']);note('removed',**proof)
    log(f"原版第 {rid} 局第 {turn} 转，已核实移除 {target}，移除币 {proof['before']} → {proof['after']}")
    close()
    return 'ok'

# English display names differ from the internal ID on some versions of the game.
ALIASES={'piggy_bank':('piggy bank',),'swear_jar':('swear jar',),'symbol_bomb_small':('small symbol bomb',),
         'symbol_bomb_big':('big symbol bomb',),'symbol_bomb_very_big':('very big symbol bomb',),
         'adoption_papers':('adoption papers',),'lunchbox':('lunchbox',),'egg_carton':('egg carton',),
         'grave_robber':('grave robber',),'coin_on_a_string':('coin on a string',),
         'fish_bowl':('fish bowl',),'guillotine':('guillotine',),'lockpick':('lockpick',),
         'shedding_season':('shedding season',)}
PACKS={'lunchbox','adoption_papers','symbol_bomb_small','symbol_bomb_big','symbol_bomb_very_big'}
SWITCHABLE=set(ALIASES)-PACKS

def item_position(slot):
    return (75,179,283,1003,1107,1211)[slot%6],81+104*(slot//6)

def hover_item(text,x):
    lines=[clean(q) for q in text.strip().splitlines() if q.strip()]
    if not lines:return False
    # The guest wraps multiword item titles, e.g. Adoption / Papers.
    # Match only the title above the rarity, never words in a description.
    head=[]
    for line in lines[:5]:
        parts=re.split(r'\b(?:very rare|uncommon|rare|common)\b',line,maxsplit=1)
        if parts[0].strip():head.append(parts[0].strip())
        if len(parts)>1:break
    title=' '.join(head).removeprefix('disabled ').removesuffix(' disabled').strip()
    return title in ALIASES.get(x,())

def item_at(s,x):
    ids,off=canonical(s)
    if ids.count(x)!=1:return None
    slot=ids.index(x)
    if slot>=36:return None
    pos=item_position(slot)
    bridge.move(*pos);time.sleep(.17)
    if not hover_item(bridge.clip(),x):
        time.sleep(.17)
        if not hover_item(bridge.clip(),x):return None
    return pos

def operate_item(trial,v,a,d,s,m,folder,allowed,log):
    x=a['name'];op=a['type'];rid=m['run_id'];ids,disabled=canonical(s)
    slot=a['slot'];pos=item_at(s,x)
    if not pos:
        debug(folder,rid,m['turn'],'item_unconfirmed',dict(target=x,action=op,tooltip=bridge.clip()[:110]))
        bridge.move(22,574)
        return False
    cur=bridge.state()
    require(check_same(s,current_save(cur['save'])) and hover_item(cur['clip'],x) and
            cur['log']==d['log'] and ids[slot]==x,'物品变更前界面状态不符')
    stop_requested()
    if op=='open':
        require(x in PACKS and slot not in disabled,'需核对主动包')
        bridge.click(*pos)
    else:
        require(x in SWITCHABLE and (op=='enable')==(slot in disabled),'需核实开关状态')
        bridge.click(*pos,right=True)
    bridge.move(23,574)
    for _ in range(17):
        time.sleep(.11);post=bridge.state();u=current_save(post['save'])
        if not allowed(post,u) or rid!=u['run_id'] or s['save_spin']!=u['save_spin']:continue
        nxt,off=canonical(u)
        if op=='open':
            if Counter(nxt)+Counter([x])==Counter(ids) and u['offers'] and (
                    native.tail(cur['log'],post['log'])==['Destroyed item - '+x] or
                    (cur['log']==post['log'] and player.prompt(post)[:1] in (['add_tile'],['add_tile_prompt']) and
                     Counter(s['symbols'])==Counter(u['symbols']))):break
        elif ids==nxt and set(off)==set(disabled)^{slot}:break
    else:
        if (op in ('disable','enable') and allowed(post,u) and check_same(s,u) and
                canonical(u)==(ids,disabled) and cur['log']==post['log']):
            debug(folder,rid,m['turn'],'switch_unchanged',dict(target=x,action=op,point=pos))
            return False
        debug(folder,rid,m['turn'],'item_unresolved',dict(target=x,action=op,point=pos))
        raise Pause('物品操作已提交，需核实状态 '+x)
    trial.game['actions'].append(dict(turn=m['turn'],action=a,confirmation='opened_pack' if op=='open' else 'switch_state',
          proof={'point':pos,'before':s['items'],'after':u['items'],'before_disabled':disabled,'after_disabled':off},
          management_view=v,**trial.assessment(v,a)))
    trial.save(post['log'])
    log(f"第 {rid} 局第 {m['turn']} 转，已核实物品 {op} {x}")
    return True

def rent_reply(trial,d,s,m,im,folder,allowed,log):
    # During a native rent email cash-out buttons are independent of the board icons.
    # Never infer payment or target from a coin amount printed in a tooltip.
    due=s['rent_amount'];balance=player.money(d,s)
    if balance is None:return False
    items=[x for x in ('swear_jar','piggy_bank') if x in (s['items'] or [])]
    if not items or s['spins_left']!=0 or balance>=due:return False
    turn=m['turn'];rid=m['run_id']
    for y in (632,579,526):
        for x in (642,574,510,448,708,771,386,830):
            bridge.move(x,y);time.sleep(.105)
            tip=bridge.clip()
            key=next((k for k in items if hover_item(tip,k)),None)
            if key is None:continue
            cur=bridge.state();ss=current_save(cur['save'])
            require(check_same(s,ss) and allowed(cur,ss) and cur['log']==d['log'] and
                    hover_item(cur['clip'],key) and player.prompt(cur)[:1]==['rent_due'],'兑现前状态变化')
            stop_requested();player.tap(x,y)
            for _ in range(16):
                time.sleep(.15);post=bridge.state();u=current_save(post['save'])
                if (allowed(post,u) and u['run_id']==rid and u['save_spin']==s['save_spin'] and
                    Counter(u['items'])+Counter([key])==Counter(s['items']) and
                    'Destroyed item - '+key in post['log'][len(cur['log']):]):break
            else:raise Pause('兑现后等待核实 '+key)
            event=dict(name=key,turn=turn,point=[x,y],before=balance,after=player.money(post,u),rent=due)
            trial.game.setdefault('cashouts',[]).append(event)
            trial.save(post['log']);debug(folder,rid,turn,'cashout',event)
            log('已核实原版到期兑现 '+str(event));return True
    bridge.move(23,574)
    return False


def queued(rows):
    return [x for z in rows if re.fullmatch(r'/root/Main/Reels/Reel[2-5]?',z['path'])
            for x in z.get('icon_types_to_be_added',[]) if type(x)==str and x!='empty' and re.fullmatch(r'[a-z0-9_]+',x)]

def current_save(save):
    # Include only names already acquired this turn and waiting for physical reel space.
    u=native.read_save(save)
    if u['ok'] and not u['spinning'] and u['symbols'] is not None:
        held=queued(map(json.loads,save.splitlines()))
        u['queued_held']=held
        u['symbols']=sorted(u['symbols']+held)
    return u
