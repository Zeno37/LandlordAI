"""Menu driver for the shared dedicated VM. Inventory operations live in ops7."""
from player import *
import re
def act(batch,d,s,m,im,raw):
    header=d['clip'].lower()
    prompts=prompt(d)
    if s['offers'] and all(x.endswith('_essence') for x in s['offers']):phase='essence'
    elif 'add a symbol' in header or prompts[:1]==['add_tile']:phase='symbol'
    elif 'add an item' in header or prompts[:1]==['add_item']:phase='item'
    elif 'add an essence' in header:phase='essence'
    else:raise Pause('未识别的选择界面 '+str(prompts)+' '+header[:120])
    offers=s['offers']
    require(offers and 1<=len(offers)<=5,'当前候选数需要核对 '+str(offers))
    roll=im.getpixel((625,252))[1]>im.getpixel((625,252))[0]+55 and orange_button(im.getpixel((603,289)))
    require(not roll or s['reroll_tokens']>=s['reroll_cost'],'重投费用与界面不符')
    v=view_for(d,s,m,phase,can_roll=roll)
    batch.attach(d)
    resuming=bool(batch.p.pending)
    if resuming:
        old=batch.p.pending['view']
        require(v==old,'候选或局面发生改变，暂停核对上次操作。')
        a=batch.p.pending['action']
    else:a=batch.p.choose(v)
    msg=f"第 {v['run_id']} 局 第 {v['turn']} 转 {phase} {offers} → {a.get('name',a['type'])}"
    log(msg)
    batch.update(stage='选择',offers=offers,decision=a.get('name',a['type']),coins=v['observation']['coins'])
    batch.save(d['log'])
    if a['type']=='take':
        x,y=int(642+316*(a['slot']-(len(offers)-1)/2)),432 if roll else 380
        if len(offers)!=3:
            if a['slot']<3 and len(offers)<=4:
                stop_requested()
                require(bridge.state()['save']==d['save'],'非标准候选发生变化')
                bridge.key(str(a['slot']+1));points=[]
                for _ in range(24):
                    time.sleep(.12);post=bridge.state()
                    if post['log']!=d['log']:break
                verification=native.verify(d['log'],post['log'],v,a,allow_automatic=True)
                require(verification['verified'],'非标准候选快捷键未确认')
                batch.p.confirm(a,before_log=d['log'],after_log=post['log'],verified=True,
                                before_sha256=digest(raw),event=verification['event'])
                batch.save(post['log']);return
            raise Pause('额外候选位置需核对')
        # Stay within the same card. Move off the icon if it only opened a tooltip.
        points=[(x+100,y)] if resuming else [(x,y),(x+100,y)]
    elif a['type']=='skip':points=[(x,312 if roll else 255) for x in (642,625,659,610)]
    elif a['type']=='reroll':
        tap(642,254)
        for attempt in range(32):
            time.sleep(.15)
            post=bridge.state()
            nxt=native.read_save(post['save'])
            if (nxt['ok'] and nxt['offers'] and nxt['offers']!=offers and
                nxt['reroll_tokens']==s['reroll_tokens']-s['reroll_cost'] and
                post['log']==d['log'] and nxt['run_id']==s['run_id']):
                time.sleep(.18)
                batch.p.confirm(a,verified=True,before_log=d['log'],after_log=post['log'],
                    before_sha256=digest(raw),after_sha256=digest(bridge.image()),
                    next_offers=nxt['offers'],reroll_tokens_after=nxt['reroll_tokens'])
                batch.save(post['log'])
                return
            if (post['log']!=d['log'] and nxt['ok'] and nxt.get('offers') and
                nxt['offers']!=offers and nxt['reroll_tokens']==s['reroll_tokens']-s['reroll_cost']):
                batch.recover(post)
                require(not batch.p.pending,'重投有额外事件，需要核对')
                return
            if attempt in (10,21) and post['log']==d['log'] and post['save']==d['save']:
                if classify(picture()[1])=='offers':tap(642,254)
        raise Pause('未确认重投后的候选和代币，停止操作')
    else:raise Pause('动作未接入当前界面')
    after=d
    for attempt,point in enumerate(points):
        if attempt or resuming:
            stop_requested()
            time.sleep(.25)
            if classify(picture()[1])!='offers':break
            after=bridge.state()
            if any(d[k]!=after[k] for k in ('save','log','log_id','status')):break
        tap(*point)
        for _ in range(15):
            time.sleep(.13)
            after=bridge.state()
            if after['log']!=d['log']:break
        if after['log']!=d['log']:break
        if after['save']!=d['save'] or classify(picture()[1])!='offers':break
    verification=native.verify(d['log'],after['log'],v,a,allow_automatic=True)
    require(verification['verified'],'动作核实未通过 '+str(verification)+' '+after['log'][-120:])
    batch.p.confirm(a,before_log=d['log'],after_log=after['log'],verified=True,
                    before_sha256=digest(raw),event=verification['event'])
    batch.save(after['log'])
    time.sleep(.18)



def large_symbol_menu(batch,d,s,m,im,raw):
    # Credit card: only the currently displayed email holds the visible options.
    pop=next(z for z in map(json.loads,d['save'].splitlines()) if 'current_floor' in z)
    item=pop['emails'][0]
    require(item.get('type')=='add_tile_prompt' and item.get('prompt') and not s['offers'] and
            im.size==(1280,720) and not s['spinning'],'需要核对大菜单')
    icons=re.findall(r'<icon_([a-z0-9_]+)>',item.get('text',''))
    names=[key.removeprefix('hover_') for key in icons]
    require(3<len(names)<=47 and len(names)==pop['symbols_to_choose_from'],'候选数和弹窗不符')
    s=dict(s,offers=names)
    roll=s['reroll_tokens']>=s['reroll_cost'] and not pop.get('hex_of_emptiness_trigger')
    view=view_for(d,s,m,'symbol',not pop.get('hex_of_hoarding_trigger'),roll)
    batch.attach(d)
    if batch.p.pending:
        require(batch.p.pending['view']==view,'原版大菜单发生了变化')
        a=batch.p.pending['action']
    else:a=batch.p.choose(view)
    batch.update(stage='大菜单',offers=names,decision=a.get('name',a['type']))
    log(f"第 {s['run_id']} 局第 {m['turn']} 转，{len(names)} 个候选，选择 {a}")
    batch.save(d['log'])
    require(a['type']=='take','大菜单的跳过或重投需确认按钮')
    i=a['slot'];x=round(62+51.05*(i%23));y=573+39*(i//23)
    bridge.move(x,y);time.sleep(.36)
    proof=bridge.state()
    require(proof['save']==d['save'] and proof['log']==d['log'] and proof['log_id']==d['log_id']
        and proof['clip'].strip() in (a['name'],icons[i]),'大菜单悬停名不一致')
    stop_requested();tap(x,y)
    for _ in range(22):
        time.sleep(.14);after=bridge.state()
        if after['log']!=d['log']:break
    ok=native.verify(d['log'],after['log'],view,a,allow_automatic=True)
    require(ok['verified'],'大菜单已提交，等待原版记录')
    batch.p.confirm(a,verified=True,before_log=d['log'],after_log=after['log'],
                    before_sha256=digest(raw),event=ok['event'])
    batch.save(after['log'])
