"""Offline training only. No dependency on Steam, VMware, browser or network."""
from pathlib import Path
import argparse, csv, hashlib, json, math, os, random, statistics, subprocess, sys, time
from datetime import datetime
from contextlib import contextmanager

ROOT=Path(__file__).resolve().parent
BIN=ROOT/'lab.exe'
RUN=ROOT/'runs/main'
ACTIONS='spin symbol item essence skip reroll remove enable disable'.split()
PAGE=1000000
TRAIN=100_000_000_000_000
VALID=TRAIN+PAGE
CHECK=TRAIN+2*PAGE
FINAL=TRAIN+3*PAGE
BENCH=99_000_000_000_000
STAGES=(TRAIN,VALID,CHECK,FINAL)
REVIEW_SECONDS=30*60
THREADS=min(8,max(1,(os.cpu_count() or 4)//2))
SCHEMA="lbal-fast-v0.8"
def require(ok,why):
    if not ok:raise ValueError(why)
def first_seed(stage,generation):
    # v0.7 uses ranges below 10**12 and above 10**16. Give each stage
    # one million independent starting seeds in the gap between those ranges.
    require(stage in STAGES and type(generation) is int and generation>=0,'种子用途或代数无效。')
    first=stage+generation*len(STAGES)*PAGE
    require(first+PAGE<=10**16,'超出 v0.8 种子范围。')
    return first
@contextmanager
def prevent_idle_sleep(enabled):
    # Thread lifetime only. Never modify a user's power plan or request a lit display.
    if not enabled:
        yield False
        return
    import ctypes
    continuous=0x80000000
    system_required=1
    previous=0
    try:
        change=ctypes.WinDLL('kernel32').SetThreadExecutionState
        change.argtypes=[ctypes.c_uint32]
        change.restype=ctypes.c_uint32
        previous=change(continuous|system_required)
    except (OSError,AttributeError):
        pass
    if previous:
        print('已临时向 Windows 申请保持系统唤醒，屏幕可以关闭。请保持供电。',flush=True)
    else:
        print('未能申请保持唤醒，请留意电脑的自动睡眠设置。',flush=True)
    try:
        yield bool(previous)
    finally:
        if previous and not change(previous|continuous):
            print('Windows 将在训练进程退出时释放唤醒请求。',flush=True)
def now():return datetime.now().strftime('%Y-%m-%d %H:%M:%S')
def load(p):
    return json.loads(Path(p).read_text('utf8'))
def save(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')
    for _ in range(30):
        try:tmp.replace(path);return
        except PermissionError:time.sleep(.05)
    tmp.replace(path)
def file_hash(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def engine(*args,stdin=''):
    p=subprocess.run([str(BIN),*map(str,args)],input=stdin,capture_output=True,
                     text=True,encoding='utf8',errors='replace',cwd=ROOT)
    require(p.returncode==0,p.stderr[-1500:] or '计算核心异常结束 '+str(p.returncode))
    return p.stdout
def init():
    global NAMES,INIT,HASH
    require(BIN.is_file(),'缺少 v0.8 高速计算核心 lab.exe。')
    HASH=file_hash(BIN)
    NAMES,values=zip(*(s.split() for s in engine('names').splitlines()))
    INIT=list(map(float,values))
    require(len(set(NAMES))==len(INIT) and len(INIT)==709,'权重名称不完整')
    require((ROOT/'baselines/start.json').is_file() and (ROOT/'baselines/prior.json').is_file(),
            '初始权重尚未导入，请运行 python -B init_baselines.py。')
    INIT=snapshot(ROOT/'baselines/start.json')['best']
def weights_line(w):
    require(len(w)==len(INIT) and all(.1<=x<=2.5 and math.isfinite(x) for x in w),'策略范围不符')
    return ' '.join(map(str,w))+'\n'
def batch(pop,threads,first,runs,domain=0):
    require(1<=threads<=64 and 1<=runs<=PAGE and len(pop)*runs<=4_000_000,'批量参数超界')
    payload=str(len(pop))+'\n'+''.join(weights_line(w) for w in pop)
    output=engine('batch',threads,first,runs,domain,stdin=payload).splitlines()
    rows=[]
    for line in output[1:]:
        p=line.split()
        wins,turns,paid=map(int,p[:3])
        bits=p[-1]
        counts=dict(zip(ACTIONS,map(int,p[4:13]),strict=True))
        failures=list(map(int,p[13:-1]))
        require(len(bits)==runs and wins==bits.count('1') and not set(bits)-set('01')
                and len(failures)==17 and sum(failures)+wins==runs and turns==counts['spin'],'模拟结果校验失败')
        rows.append(dict(runs=runs,wins=wins,rate=wins/runs,turns=turns,paid=paid,
                  value=float(p[3]),actions=counts,failures=failures,bits=bits))
    require(len(rows)==len(pop),'模型数量不匹配')
    return rows,float(output[0])
def wilson(w,n):
    z=1.96
    a=w/n+z*z/(2*n)
    h=z*math.sqrt((w/n)*(1-w/n)/n+z*z/(4*n*n))
    return [max(0,(a-h)/(1+z*z/n)),min(1,(a+h)/(1+z*z/n))]
def summary(r):
    bits=r['bits']
    chunks=[len(k) for k in bits.split('0')]
    x={k:v for k,v in r.items() if k!='bits'}
    x.update(streak=max(chunks),interval95=wilson(r['wins'],len(bits)),
             streak_windows={str(k):sum(max(z-k+1,0) for z in chunks) for k in (3,5,10)},
             streak_blocks={str(k):dict(total=len(bits)//k,
                 wins=sum(bits[i:i+k]=='1'*k for i in range(0,len(bits)-k+1,k))) for k in (3,5,10)})
    return x

def rent_progress(row):
    # Failure bin k means k payments completed. A win can also end the run
    # early, so only report progression through the regular rent periods.
    n=row['runs']
    return {str(i):dict(reached=n-sum(row['failures'][:i]),
                        rate=(n-sum(row['failures'][:i]))/n) for i in (5,6,7,8,9,10,12)}
def compare(a,b):
    # Paired comparison. Both policies receive the same list of starting seeds.
    pairs=list(zip(a['bits'],b['bits'],strict=True))
    gain=pairs.count(('0','1'));loss=pairs.count(('1','0'));n=len(pairs)
    delta=(gain-loss)/n
    se=math.sqrt(max(0.,(gain+loss)/n-delta*delta)/max(1,n-1))
    return dict(gain=gain,loss=loss,delta=delta,se=se,
                interval95=[max(-1,delta-1.96*se),min(1,delta+1.96*se)])
def check_state(s):
    require(s['schema']==SCHEMA and s['engine']==HASH and s['names']==list(NAMES),
            '运行核心或模型格式发生变化，请用独立的 --out 目录。')
    weights_line(s['best'])
    return s
def snapshot(p):
    require(p.is_file(),'未找到训练进度，请先训练或指定 --out。')
    return check_state(load(p))
def bench(threads,runs,path):
    batch([INIT],threads,BENCH-1000,200)
    data=[]
    for t in sorted({1,threads}):
        for mode in [0,1] if t==threads else [0]:
            start=time.perf_counter()
            (r,),sec=batch([INIT],t,BENCH,runs,mode)
            wall=time.perf_counter()-start
            d=dict(threads=t,domain=['standard','stress'][mode],runs=runs,seconds=wall,
                   engine_seconds=sec,episodes_per_second=runs/wall,spins_per_second=r['turns']/wall,
                   mean_turns=r['turns']/runs,seed=BENCH,sha256=hashlib.sha256(r['bits'].encode()).hexdigest())
            data.append(d)
            print(f"{t} 线程 {d['domain']}，{runs:,} 局，平均 {d['mean_turns']:.1f} 转，每秒 {runs/wall:,.0f} 完整局、{r['turns']/wall:,.0f} 转，耗时 {wall:.2f} 秒。",flush=True)
    require(data[0]['sha256']==data[-2]['sha256'],'单线程与多线程胜负序列不同')
    if path:save(path,dict(time=now(),engine=HASH,results=data))
def population(state):
    # Antithetic mutations on shared seeds. Randomness is keyed by generation for resume.
    p=state['config'];g=state['generation']+1
    rng=random.Random(8_000_000_000+g)
    best=state['best'];mu=state['center'];sigma=state['sigma']
    pool=[best,mu]
    for i in range(p['population']//2-1):
        center=best if i%3==0 else mu
        delta=[std*rng.gauss(0,1) for std in sigma]
        for sign in (1,-1):
            pool.append([max(.1,min(2.5,m+sign*d)) for m,d in zip(center,delta)])
    return pool
def update(s,threads):
    import learn
    g=s['generation']+1;pop=population(s);p=s['config']
    n=p['samples'];v=p['validation'];count=p['interventions']
    train_seed,select_seed,gate_seed=(first_seed(k,g) for k in (TRAIN,VALID,CHECK))
    raw,_=batch(pop,threads,train_seed,n,2)
    ranking=sorted(range(len(pop)),key=lambda i:raw[i]['value'],reverse=True)
    elites=[pop[i] for i in ranking[:max(3,len(pop)//5)]]
    avg=[statistics.fmean(row) for row in zip(*elites)]
    spread=[statistics.pstdev(row) for row in zip(*elites)]
    # Only randomized training runs get the intervention hook. Each valid pair
    # shares the entire state until the one altered action.
    rows=engine('contrast',threads,train_seed+500000,count,stdin=weights_line(s['best']))
    paired=learn.accumulate(s,rows)
    prior=snapshot(ROOT/'baselines/prior.json')['best']
    from selection import named_candidates, evaluate_candidates
    proposals=named_candidates(s['best'],pop,ranking,avg,
                               learn.candidate(s,1.2),learn.candidate(s,9.,200,prior))
    contender,gate,eval_episodes=evaluate_candidates(
        proposals,threads,v,select_seed,gate_seed,batch=batch,compare=compare,promote=promote)
    if gate['accepted']:
        s['best']=contender[:];s['version']+=1
    s['center']=[.35*a+.40*b+.25*c for a,b,c in zip(s['center'],avg,s['best'])]
    s['sigma']=[min(.35,max(.062 if i<42 else .024,.68*a+.32*b)) for i,(a,b) in enumerate(zip(s['sigma'],spread))]
    s['generation']=g
    s['episodes']+=len(pop)*n+count+paired+eval_episodes
    return dict(**gate,train_best=raw[ranking[0]]['rate'],train_first=train_seed,
                select_first=select_seed,gate_first=gate_seed,
                interventions=paired,credit_total=s['credit']['total'])

def promote(comp,robust):
    # Stronger per-comparison evidence. Long searches still need external validation.
    return (comp['delta']>max(.0025,3.0*comp['se']) and robust['delta']>=-.003
            and comp['gain']+comp['loss']>=25)

def calibration(engine_hash):
    # This diagnostic concerns the engine only. Never pass the observed outcomes
    # to policy selection or use them as a correction factor on the win rate.
    try:
        d=load(ROOT/'validation/diagnostic.json')
        if d['engine']!=engine_hash:return {}
        result={'sessions':d['sessions'],'boards':d['bands']['1-90']['n'],'bands':{}}
        for label in ('1-5','6-16','17-36','37-52','53-90','1-90'):
            b=d['bands'][label]
            result['bands'][label]={'n':b['n'],'mean_actual':b['mean_actual'],
                'mae':b['v05_prior']['mae'],'bias':b['v05_prior']['bias'],
                'median_abs':b['v05_prior']['median_abs']}
        return result
    except (OSError,TypeError,KeyError,ValueError):
        return {}
def report_text(report,path):
    lines=['幸运房东 AI   /   v0.8   /   20 楼离线模拟',
           f"第 {report['generation']} 代   策略 v{report['version']}    {report['time']}",
           '初始权重来自 v0.7 第 6644 代的 v21。两组均运行 v0.8 决策算法并共享起始种子。',
           '下列胜率只用于评估 v0.8 下的权重变化，原版实战需另行核验。']
    if report.get('same_weights'):
        lines.append('两份权重完全相同，每个条件只模拟一次。')
    for label,desc in [('standard','标准条件'),('stress','压力条件')]:
        r=report[label];lo,hi=r['interval95'];d=r['paired'];a,b=d['interval95']
        lines+=['',desc, '─'*30,
                f"初始胜率 {r['initial']['rate']:.2%}    当前 {r['wins']:,} 胜 / {r['runs']:,} 局 = {r['rate']:.2%}",
                f"当前胜率的 95% 区间为 {lo:.2%} 至 {hi:.2%}",
                f"同种子胜率差 {100*d['delta']:+.2f} 个百分点，近似 95% 区间为 {100*a:+.2f} 至 {100*b:+.2f} 个百分点",
                f"按种子顺序最长 {r['streak']} 连胜。初始策略最长 {r['initial']['streak']} 连胜。"]
        for k,q in r['streak_blocks'].items():
            lines.append(f"每 {k} 局固定分一组，整组全胜 {q['wins']:,} / {q['total']:,} 组，比例 {q['wins']/q['total']:.2%}")
        if 'rent_progress' in r:
            lines+=['','完成各期交租的累计占比（初始 → 当前）']
            for i,z in r['rent_progress'].items():
                start=r['initial']['rent_progress'][i]
                lines.append(f"第 {i:>2} 期   {start['rate']:.2%} → {z['rate']:.2%}    {z['reached']:,} / {r['runs']:,}")
        loss=sorted(enumerate(r['failures']),key=lambda x:-x[1])
        labels=[('第 '+str(i+1)+' 期未付租金' if i<16 else '达到转数上限')+f' {n:,} 局' for i,n in loss[:3] if n]
        if labels:lines.append('最常见的失败原因有 '+'、'.join(labels)+'。')
    lines+=['','分组之间不重叠，不足一组的尾数忽略。最长连胜受样本量和排列顺序影响。',
            '同一代再次评估沿用同一批种子。胜率区间只反映抽样波动，不包含规则误差。']
    audit=report.get('engine_check')
    if audit:
        lines+=['','和原版历史盘面的差距','─'*30,
                f"本版引擎按 {audit['sessions']} 局的 {audit['boards']:,} 个转前盘面复算，尽量沿用前一转可匹配的加成。",
                '以下按单转毛收入比较，单位为金币。负偏差表示模拟平均少算了。']
        for label,b in audit['bands'].items():
            lines.append(f"第 {label} 转（{b['n']} 个盘面）   平均绝对误差 {b['mae']:.2f}   平均偏差 {b['bias']:+.2f}")
        lines+=['这是同一计算核心的历史校准结果，未验证当前策略在原版的胜率。',
                '候选掉率、后期倍率、精华与部分房东条款仍有近似。']
    else:
        lines+=['','本次没有找到与当前计算核心相匹配的原版校准报告。']
    (path/'评估结果.txt').write_text('\n'.join(lines)+'\n',encoding='utf-8-sig')
def evaluate(s,path,threads,runs,*,details=True):
    # Separate, never-used-for-promotion holdouts. A different range per checkpoint.
    require(32<=runs<=500000,'每组评估局数须在 32 至 500000 之间。')
    check_state(s)
    same=s['best']==INIT
    first=first_seed(FINAL,s['generation'])
    report=dict(schema=SCHEMA,source='simulation',engine=HASH,engine_check=calibration(HASH),version=s['version'],
                generation=s['generation'],time=now(),same_weights=same,
                baseline_sha256=file_hash(ROOT/'baselines/start.json'))
    for domain,label in enumerate(['standard','stress']):
        seed=first+domain*500_000
        rows,_=batch([INIT] if same else [INIT,s['best']],threads,seed,runs,domain)
        if same:rows.append(rows[0])
        diff=compare(*rows)
        info=report[label]=dict(**summary(rows[1]),first=seed,initial=summary(rows[0]),paired=diff)
        info['initial']['rent_progress']=rent_progress(rows[0])
        info['rent_progress']=rent_progress(rows[1])
        if details:
            with (path/(label+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
                out=csv.writer(f);out.writerow(['seed','initial','selected'])
                out.writerows((seed+i,a,b) for i,(a,b) in enumerate(zip(rows[0]['bits'],rows[1]['bits'])))
        print(f"{label} 初始 {rows[0]['rate']:.2%}，当前 {info['wins']}/{runs} = {info['rate']:.2%}，最长 {info['streak']} 连胜，同种子差 {diff['delta']*100:+.2f} 个百分点。",flush=True)
    save(path/'report.json',report)
    report_text(report,path)
    print('评估摘要已保存到',path/'评估结果.txt',flush=True)
    return report

@contextmanager
def writer(folder):
    import msvcrt
    folder.mkdir(exist_ok=True,parents=True)
    with (folder/'session.lock').open('a+b') as lock:
        lock.seek(0)
        try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:raise ValueError('这个目录已经有训练或评估进程。')
        try:yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
def save_model(folder,s):
    save(folder/'checkpoint.json',{**s,'history':s['history'][-1:]})
    latest={k:s[k] for k in ('schema','engine','names','generation','version','best')}
    save(folder/'model.json',latest)
    name=folder/'versions'/('v%04d.json'%s['version'])
    if not name.exists():save(name,latest)
def repair_log(path,state):
    # A checkpoint is committed before its log line. Stream old lines on resume
    # so RAM usage stays bounded even after many long sessions.
    log=path/'history.jsonl'
    if not state['history']:return
    tmp=log.with_suffix('.tmp')
    with tmp.open('wb') as out:
        if log.exists():
            prev=0
            with log.open('rb') as f:
                for line in f:
                    try:g=json.loads(line)['generation']
                    except (ValueError,KeyError,TypeError):continue
                    if type(g) is int and prev<g<state['generation']:
                        out.write(line.rstrip(b'\r\n')+b'\n')
                        prev=g
        out.write((json.dumps(state['history'][-1],ensure_ascii=False)+'\n').encode('utf8'))
    tmp.replace(log)
def review(s,path,threads,tests):
    folder=path/'reviews'/('g%08d'%s['generation'])
    save(folder/'model.json',{k:s[k] for k in ('schema','engine','names','generation','version','best')})
    report=evaluate(s,folder,threads,tests,details=False)
    save(path/'review.json',report)
def archive_previous(state,path):
    # Preserve the evidence for the previous model before replacing its final report.
    if not (path/'report.json').is_file():return
    try:
        report=load(path/'report.json')
        if report['engine']!=HASH or report['generation']>state['generation']:return
        source=state if state['version']==report['version'] else snapshot(path/'versions'/('v%04d.json'%report['version']))
        if source['version']!=report['version']:return
    except (OSError,KeyError,ValueError,TypeError):return
    folder=path/'reviews'/('start-g%08d'%report['generation'])
    if (folder/'report.json').exists():return
    report['engine_check']=calibration(HASH)
    save(folder/'model.json',{**{k:source[k] for k in ('schema','engine','names','version','best')},
                               'generation':report['generation']})
    report_text(report,folder)
    save(folder/'report.json',report)
def low_battery():
    import ctypes
    buf=ctypes.create_string_buffer(12)
    return (ctypes.windll.kernel32.GetSystemPowerStatus(buf) and buf.raw[0]==0 and buf.raw[2]<40)
def train(args,awake=False):
    path=args.out
    mode='continuous' if args.continuous else 'timed' if args.hours is not None else 'generations'
    overnight=mode!='generations'
    duration=None
    if mode=='timed':
        require(math.isfinite(args.hours) and 0<args.hours<=24*365,'运行时长须大于 0 且不超过 8760 小时。')
        duration=args.hours*3600
    if not overnight:require(args.generations>0,'额外代数须为正整数。')
    config=dict(population=args.population,samples=args.samples,validation=args.validation,interventions=args.interventions)
    require(4<=args.population<=128 and args.population%2==0 and args.population*args.samples<=4_000_000
            and 1<=args.interventions<=500000 and 16<=args.samples<=30000 and 32<=args.validation<=250000 and args.validation%2==0,
            '请检查种群规模、模拟局数、验证局数，种群规模和验证局数须为偶数。')
    if (path/'checkpoint.json').exists():
        state=snapshot(path/'checkpoint.json')
        require(config==state['config'],'这个目录已有不同的训练配置，请使用相同配置，或另选 --out。')
    else:
        require(not (path/'model.json').exists(),'缺少断点文件，已避免覆盖之前的模型。')
        state=dict(schema=SCHEMA,engine=HASH,names=list(NAMES),generation=0,version=0,
                   episodes=0,seconds=0.,best=INIT[:],center=INIT[:],sigma=[.14]*42+[.045]*(len(INIT)-42),
                   config=config,history=[])
        save_model(path,state)
    total=None if overnight else state['generation']+args.generations
    if total is not None:first_seed(FINAL,total)
    flag=path/'STOP'
    if flag.exists():flag.unlink()
    repair_log(path,state)
    if overnight:archive_previous(state,path)
    begin=time.monotonic()
    end=begin+duration if duration else None
    end_text=datetime.fromtimestamp(time.time()+duration).strftime('%Y-%m-%d %H:%M:%S') if duration else None
    next_review=begin+REVIEW_SECONDS
    next_print=begin
    def due():return end is not None and time.monotonic()>=end
    def progress(status,note):
        last=dict(state['history'][-1]) if state['history'] else dict(accepted=False,baseline=None,candidate=None)
        last.update(state=status,note=note,total=total,threads=args.threads,updated=now(),pid=os.getpid(),
            mode=mode,duration_seconds=duration,scheduled_end=end_text,awake=awake and status in ('running','testing'),
            remaining_seconds=max(0,end-time.monotonic()) if end else None,
            seconds=state['seconds'],generation=state['generation'],version=state['version'],
            episodes=state['episodes'],speed=state['episodes']/max(.0001,state['seconds']))
        save(path/'progress.json',last)
        return last
    progress('running','仅使用本地高速仿真。')
    try:
        target=f'预计于 {end_text} 结束训练后评估' if end else ('持续到手动停止' if overnight else f'到第 {total} 代为止')
        print(f"从第 {state['generation']} 代继续，{target}。使用 {args.threads} 个线程。",flush=True)
        if overnight:print('每代保存，每半小时另存一次评估。双击 03 可提前停止并评估。',flush=True)
        paused=False
        while total is None or state['generation']<total:
            if overnight and low_battery():
                progress('paused','未接电且电量低于 40%，保护性暂停。')
                print('电量低，已保留断点。',flush=True)
                return
            if flag.exists():
                paused=True
                break
            if due():break
            if overnight and time.monotonic()>=next_review:
                progress('running','正在另存阶段模型并评估。')
                review(state,path,args.threads,args.tests)
                next_review=time.monotonic()+REVIEW_SECONDS
                continue
            started=time.perf_counter()
            detail=update(state,args.threads)
            state['seconds']+=time.perf_counter()-started
            row=dict(**detail,generation=state['generation'],version=state['version'],
                     episodes=state['episodes'],seconds=state['seconds'],updated=now(),
                     speed=state['episodes']/max(.0001,state['seconds']),total=total,state='running')
            state['history']=[row]
            save_model(path,state)
            with (path/'history.jsonl').open('a',encoding='utf8') as f:
                f.write(json.dumps(row,ensure_ascii=False)+'\n')
            progress('running','新策略通过验证，已保存。' if row['accepted'] else '继续使用当前策略。')
            if not overnight or time.monotonic()>=next_print:
                step=str(row['generation'])+('/'+str(total) if total else '')
                status=(f"验证 {row['baseline']:.2%} → {row['candidate']:.2%}" if row['gate_runs']
                        else "无不同候选，跳过验证")
                print(f"第 {step} 代　{row['episodes']:,} 局　{row['speed']:,.0f} 局/秒　"
                      f"单步对照 {row['interventions']:,} 对　{status}　版本 {row['version']}",flush=True)
                next_print=time.monotonic()+30
        if (paused or flag.exists()) and not overnight:
            progress('paused','已保存断点，重新启动可继续。')
            print('已保存并暂停。')
            return
        progress('testing','固定参数，正在独立评估。')
        evaluate(state,path,args.threads,args.tests)
        if paused:progress('paused','已保存并完成独立评估，重新启动可继续。')
        else:progress('done','训练、校验和独立评估已完成。')
    except KeyboardInterrupt:
        state=snapshot(path/'checkpoint.json')
        progress('paused','已保留上一完整训练代。')
    except Exception as e:
        state=snapshot(path/'checkpoint.json')
        progress('failed',str(e));raise

def test(threads):
    print(engine('selftest').strip())
    a,_=batch([INIT],1,BENCH+20_000_000,1200,2)
    b,_=batch([INIT],threads,BENCH+20_000_000,1200,2)
    require(a==b,'并行结果不一致')
    for seed in range(12):
        seed+=BENCH+20_000_000
        trace=engine('trace',seed,int((seed-BENCH)%4==3),stdin=weights_line(INIT))
        last=list(csv.DictReader(trace.splitlines()))[-1]
        require(int(last['action']=='victory')==int(a[0]['bits'][seed-BENCH-20_000_000]),'复盘不符')
    print('并行复现与逐局复盘一致。')
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('task',choices=('train','eval','test','bench','trace','stop','status'))
    p.add_argument('--out',type=Path,default=RUN)
    p.add_argument('--threads',type=int,default=THREADS)
    schedule=p.add_mutually_exclusive_group()
    schedule.add_argument('--generations',type=int,default=80,help='额外训练代数')
    schedule.add_argument('--hours',type=float,help='训练时长，单位为小时，可以带小数')
    schedule.add_argument('--continuous',action='store_true',help='训练直至收到停止请求')
    p.add_argument('--interventions',type=int,default=24576)
    p.add_argument('--population',type=int,default=16)
    p.add_argument('--samples',type=int,default=384)
    p.add_argument('--validation',type=int,default=4096)
    p.add_argument('--tests',type=int,default=20000)
    p.add_argument('--runs',type=int,default=20000)
    p.add_argument('--seed',type=int,default=678901)
    p.add_argument('--stress',action='store_true')
    p.add_argument('--model',type=Path)
    p.add_argument('--save',type=Path)
    args=p.parse_args()
    if args.task=='stop':
        args.out.mkdir(parents=True,exist_ok=True)
        (args.out/'STOP').touch()
        print('已请求在本代结束后保存并停止。');return
    if args.task=='status':
        print(json.dumps(load(args.out/'progress.json'),ensure_ascii=False,indent=2));return
    require(1<=args.threads<=64 and 32<=args.tests<=500000,'线程须为 1–64，评估局数须为 32–500000。')
    init()
    if args.task=='train':
        with writer(args.out),prevent_idle_sleep(args.hours is not None or args.continuous) as awake:
            train(args,awake)
    elif args.task=='eval':
        with writer(args.out):
            model=args.out/'checkpoint.json'
            if not model.is_file():
                model=args.out/'model.json'
            if not model.is_file():
                model=ROOT/'baselines/start.json'
                print('当前目录暂无训练进度，使用 v0.8 初始权重。')
            s=snapshot(model)
            evaluate(s,args.out,args.threads,args.tests)
    elif args.task=='test':test(args.threads)
    elif args.task=='bench':bench(args.threads,args.runs,args.save)
    elif args.task=='trace':
        model=args.model or args.out/'model.json'
        w=snapshot(model)['best'] if model.is_file() or args.model else INIT
        text=engine('trace',args.seed,int(args.stress),stdin=weights_line(w))
        if args.save:
            args.save.parent.mkdir(parents=True,exist_ok=True)
            args.save.write_text(text,encoding='utf-8-sig')
            print('已保存模拟决策明细',args.save)
        else:print(text)
if __name__=='__main__':
    try:main()
    except (ValueError,OSError,KeyError,IndexError) as e:sys.exit(str(e))

