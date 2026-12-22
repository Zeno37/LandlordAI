"""Build policy tools with the workspace C++17 compiler. Intermediate files stay outside outputs."""
from pathlib import Path
import os,sys,subprocess,shutil
root=Path(__file__).resolve().parent
work=root.parents[1]/'work'
tmp=work/'v08/build'
tmp.mkdir(exist_ok=True,parents=True)
zig=work/'v05/tools/ziglang/zig.exe'
compiler=[str(zig),'c++'] if zig.is_file() else ['clang++']
env=dict(os.environ,ZIG_LOCAL_CACHE_DIR=str(tmp/'cache'),ZIG_GLOBAL_CACHE_DIR=str(tmp/'global'),TEMP=str(tmp),TMP=str(tmp))
if os.name=='nt':
    import ctypes
    kernel=ctypes.windll.kernel32
    mask,sm=ctypes.c_size_t(),ctypes.c_size_t()
    if kernel.GetProcessAffinityMask(ctypes.c_void_p(-1),ctypes.byref(mask),ctypes.byref(sm)):
        cpus=[1<<i for i in range(64) if mask.value&(1<<i)]
        kernel.SetProcessAffinityMask(ctypes.c_void_p(-1),ctypes.c_size_t(sum(cpus[-4:])))
targets={'sample':('src/sample.cpp',tmp/'sample.exe',[]),
         'testlab':('src/engine_ai.cpp',tmp/'testlab.exe',['-DEV8_TEST']),
         'lab':('src/engine_ai.cpp',root/'lab.exe',[]),
         'decision':('live/decision.cpp',root/'live/fast_policy.exe',[]),
         'advisor':('live/decision.cpp',root/'live/advisor_score.exe',['-DEV8_EXPLAIN'])}
for name in sys.argv[1:] or ['lab','decision','advisor']:
    source,dest,extra=targets[name]
    out=tmp/(name+'.exe')
    print('building',name,flush=True)
    subprocess.run([*compiler,str(root/source),'-std=c++17','-O3','-g0','-DNDEBUG',*extra,'-o',str(out)],check=True,env=env,cwd=tmp)
    if out!=dest:shutil.copyfile(out,dest)
    print('ready',dest,flush=True)
