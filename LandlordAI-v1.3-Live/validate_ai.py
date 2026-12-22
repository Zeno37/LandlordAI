"""Paired evaluation. The test build accepts masks, the shipped build has no run-time mask."""
from pathlib import Path
import hashlib,os,sys,subprocess,json,csv,math
import run
root=Path(__file__).resolve().parent
old=root.parent/'LandlordAI-Fast-v0.7'
work=root.parents[1]/'work/v08/build'
model=old/'runs/real/g006644_v0021/model.json'
w=run.load(model)['best']
payload='1\n'+' '.join(map(str,w))+'\n'
def one(bin,mask,domain,first,n):
    env=dict(os.environ,LBAL8_TEST_MASK=str(mask))
    raw=subprocess.run([str(bin),'batch','2',str(first),str(n),str(domain)],env=env,input=payload,text=True,
                    capture_output=True,check=True).stdout.splitlines()
    t=raw[1].split()
    bits=t[-1]
    assert len(bits)==n and int(t[0])==bits.count('1') and n-int(t[0])==sum(map(int,t[13:-1]))
    return dict(wins=int(t[0]),runs=n,rate=int(t[0])/n,bits=bits,actions=dict(zip('spin symbol item essence skip reroll remove enable disable'.split(),map(int,t[4:13]),strict=True)),
                failures=list(map(int,t[13:-1])),streak=max(map(len,bits.split('0'))))
def compare(tag,domain,first,n,masks,export=False):
    res=dict(source='simulation',seed=first,n=n,domain=domain,model=run.file_hash(model),arms={})
    b=one(old/'lab.exe',0,domain,first,n)
    res['baseline']={k:v for k,v in b.items() if k!='bits'}
    print(tag,'base',b['wins'],flush=True)
    for opt in masks:
        binary=(root/'lab.exe') if opt=='release' else (work/'testlab.exe')
        r=one(binary,opt,domain,first,n)
        if opt==0:assert r==b
        comp=run.compare(b,r)
        print(tag,opt,r['wins'],round(comp['delta']*100,4),[round(x*100,4) for x in comp['interval95']],flush=True)
        if export:
            with (root/'validation'/(tag+'_'+str(opt)+'.csv')).open('w',encoding='utf8',newline='')as f:
                wc=csv.writer(f)
                wc.writerow(['seed','v07','v08'])
                wc.writerows((first+i,x,y)for i,(x,y)in enumerate(zip(b['bits'],r['bits'])))
        del r['bits']
        res['arms'][str(opt)]={**r,'paired':comp}
        run.save(root/'validation'/(tag+'.json'),res)
if __name__=='__main__':
    tag=sys.argv[1]
    if tag=='screen':
        for d,label in enumerate(['screen','screen_hard']):
            compare(label,d,820130000000+1000000*d,12000,[0,1,3,5,9,17,33,65,129,1+2+4+16+128])
    if tag=='refine':
        for d,label in enumerate(['refine','refine_hard']):
            compare(label,d,820140000000+1000000*d,22000,list(map(int,sys.argv[2:])))
    if tag=='confirm':
        for d,label in enumerate(['confirm','confirm_hard']):
            compare(label,d,820150000000+1000000*d,50000,['release'],True)
