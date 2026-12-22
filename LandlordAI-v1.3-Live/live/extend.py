"""Local helper for the provisioned private VM. No effect unless explicitly run."""
from pathlib import Path
import sys,subprocess as sp,argparse
from results import run
ROOT=run.ROOT
HERE=Path(__file__).resolve().parent
VM=ROOT.parent/'LandlordAI-VM-v0.4'

def freeze(base):
    """Read one atomically published model, never the mutable training checkpoint."""
    run.init()
    path=ROOT/'runs/main/model.json'
    if not path.is_file():
        path=ROOT/'baselines/start.json'
    model=run.snapshot(path)
    folder=base/('g%06d_v%04d'%(model['generation'],model['version']))
    run.require(not folder.exists(),'同一代已有冻结的评估模型，可用 14 续测。')
    folder.mkdir(parents=True)
    run.save(folder/'model.json',model)
    print('已冻结 v0.8 策略，来源',path,flush=True)
    return folder

def target_games(folder, n, count):
    status=folder/'status.json'
    if status.is_file():
        state=run.load(status)
        if (folder/'pending.json').exists() or state.get('state') in ('stopped','running'):
            # A pause on a victory email occurs between games, after the
            # previous pending file has been retired. Resume only the remainder.
            target=int(state['requested'])
            if n<target<=200:
                return target
            run.require(not (folder/'pending.json').exists(),'上次评估局数异常，请核对本批状态。')
    run.require(1<=count<=200-n,'单批可累计到 200 局。')
    return n+count

def main():
    p=argparse.ArgumentParser()
    p.add_argument('task',choices=['watch','extend','new','report'])
    p.add_argument('--count',type=int,default=3)
    args=p.parse_args()
    if args.task!='report':
        run.require((VM/'watch.py').is_file() and (ROOT.parents[1]/'work/v04/vm').is_dir(),
                    '需要本机已配置的 v0.4 专用虚拟机。')
    if args.task=='watch':
        return sp.call([sys.executable,'-B','watch.py'],cwd=VM)
    base=ROOT/'runs/real'
    if args.task!='report':
        run.require(1<=args.count<=200,'请指定 1–200 局。')
    pending=[f.parent for f in base.glob('*/pending.json')]
    existing=sorted([f.parent for f in base.glob('*/model.json')],key=lambda f:f.stat().st_mtime_ns)
    run.require(len(pending)<=1,'有多份未完成的评估，请核对局号。')
    if args.task=='new':
        run.require(not pending and not (VM/'data/checkpoint.json').exists(),'先处理上次暂停的原版局面。')
        folder=freeze(base)
    else:
        run.require(existing,'还没有冻结的实测模型。')
        folder=pending[0] if pending else existing[-1]
    records=folder/'results.jsonl'
    n=len(records.read_bytes().splitlines()) if records.exists() else 0
    if args.task!='report':
        target=target_games(folder,n,args.count)
        run.init()
        model=run.snapshot(folder/'model.json')
        print(f"原版 20 楼。固定 v0.8 第 {model['generation']} 代的策略 v{model['version']}。此前 {n} 局，再测 {target-n} 局。",flush=True)
        result=sp.call([sys.executable,'-B','-u',str(HERE/'trial.py'),str(folder),'--games',str(target)],cwd=HERE)
        if result:
            print('请看实机监看窗口和本批状态文件。',folder)
            if (folder/'status.json').is_file():
                print(run.load(folder/'status.json').get('note',''))
            return result
    if records.exists():
        from review import review
        review(folder)
        print('试跑报告已保存到',folder/'试跑报告.md')
    elif args.task=='report':
        print('本批尚无核实结局，暂不计算胜率。',folder)
    return 0
if __name__=='__main__':
    try:sys.exit(main())
    except (ValueError,OSError) as exc:sys.exit(str(exc))

