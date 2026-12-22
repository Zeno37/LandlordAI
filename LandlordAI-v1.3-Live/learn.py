"""Paired single-choice rollouts. The experiment changes one legal action, only during learning."""
import math
OFFSET=42
def contrast(rows,size):
    # The targets include a small progress term for two failed rollouts.
    count=[0]*size; score=[0.]*size; pairs=0
    for line in rows.splitlines():
        a,b,x,y,p,q=map(int,line.split())
        if not(OFFSET<=a<size and OFFSET<=b<size and a!=b and x in (0,1) and y in (0,1) and 0<=p<=16 and 0<=q<=16):
            raise ValueError('动作对照数据错误')
        d=float(x-y) if (x or y) else .18*(min(p,12)-min(q,12))/12
        pairs+=1
        count[a]+=1;count[b]+=1;score[a]+=d;score[b]-=d
    return count,score,pairs

def accumulate(s,rows):
    n=len(s['best'])
    count,score,pairs=contrast(rows,n)
    old=s.setdefault('credit',dict(count=[0.]*n,score=[0.]*n,total=0))
    old['count']=[a*.96+b for a,b in zip(old['count'],count)]
    old['score']=[a*.96+b for a,b in zip(old['score'],score)]
    old['total']+=pairs
    return pairs

def candidate(s,gain,prior=180,anchor=None):
    w=s['best'][:];a=s['credit']
    for i in range(OFFSET,len(w)):
        n=a['count'][i]; d=a['score'][i]
        if n<20:continue
        # Shrink estimates for rare actions. Changes are in bounded score units.
        effect=d/(n+prior)
        target=w[i]+gain*effect if anchor is None else anchor[i]+gain*effect
        w[i]=max(.1,min(2.5,w[i]+max(-.54,min(.54,target-w[i]))))
    return w
