"""Start a bounded local process only when the user launches this script."""
import os
import sys
import subprocess as sp
import time
import run

def start(path, hours=8, extra=(), show=True):
    path=path.resolve()
    path.mkdir(exist_ok=True,parents=True)
    log=path/'overnight.log'
    flags=sp.CREATE_NO_WINDOW|sp.CREATE_NEW_PROCESS_GROUP
    env=dict(os.environ,PYTHONUTF8="1",PYTHONIOENCODING="utf-8")
    with log.open('ab',buffering=0) as stream:
        stream.write(('\n'+run.now()+'  请求启动后台训练\n').encode('utf8'))
        task=sp.Popen([sys.executable,'-B','-u','run.py','train','--hours',str(hours),'--out',str(path),*extra],
                      cwd=run.ROOT,stdin=sp.DEVNULL,stdout=stream,stderr=sp.STDOUT,env=env,creationflags=flags)
        for attempt in range(200):
            if task.poll() is not None:
                with log.open('rb') as f:
                    f.seek(max(0,log.stat().st_size-900))
                    print(f.read().decode('utf8','replace'),flush=True)
                raise RuntimeError('新训练进程已退出，请查看上述信息。已有训练不会被重复启动。')
            try:
                p=run.load(path/'progress.json')
                if p.get('pid')==task.pid and p.get('state')=='running':break
            except (OSError,ValueError):pass
            time.sleep(.1)
        else:
            raise RuntimeError('启动状态尚未确认，请打开 02 核对进度。记录在 '+str(log))
        print(f"后台进程 {task.pid} 已启动，预计 {p['scheduled_end']} 开始最终评估。双击 03 可提前停止。",flush=True)
        if show:
            sp.Popen([sys.executable,'-B','dashboard.py'],cwd=run.ROOT,env=env,stdin=sp.DEVNULL,
                     stdout=stream,stderr=sp.STDOUT,creationflags=flags)
        return task

if __name__=='__main__':
    try:start(run.RUN)
    except (RuntimeError,OSError) as e:sys.exit(str(e))

