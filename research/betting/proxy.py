import pandas as pd, numpy as np, glob
fs=[f for f in sorted(glob.glob('/mnt/user-data/outputs/slate_2026-1[12]-*.csv')) if f>='/mnt/user-data/outputs/slate_2026-11-21' and 'fair' not in f and 'early' not in f]
rows=[]
for f in fs:
    d=pd.read_csv(f)
    if 'model_home' not in d: continue
    w=1.0 if f>'/mnt/user-data/outputs/slate_2026-11-27' else 0.6
    for r in d.itertuples():
        a,h=r.game.split(' @ '); rows.append((a,h,r.model_home,w))
R=pd.DataFrame(rows,columns=['a','h','mh','w']).drop_duplicates()
teams=sorted(set(R.a)|set(R.h)); ix={t:i for i,t in enumerate(teams)}
X=np.zeros((len(R),len(teams)+1))
for k,(a,h) in enumerate(zip(R.a,R.h)): X[k,ix[h]]=1; X[k,ix[a]]=-1; X[k,-1]=1
W=np.diag(R.w); b=np.linalg.solve(X.T@W@X+0.3*np.diag([1]*len(teams)+[0]),X.T@W@R.mh)
r=pd.Series(b[:-1],index=teams); r-=r.mean(); hca=b[-1]
print('games used',len(R),'teams',len(teams),'hca %.2f'%hca, '| fit MAE %.2f'%np.abs(X@b-R.mh).mean())
print(r.round(1).sort_values(ascending=False).to_dict())
r.to_csv('/tmp/claude-0/s/465710659389/scratchpad/proxy_ratings.csv')
from statistics import NormalDist; N=NormalDist(0,12.5)
def proj(a,h,line,adj=0.0,mla=None,mlh=None,lab=''):
    m=r[h]-r[a]+hca+adj
    if abs(m)>=9: m-=np.sign(m)*0.45
    e=m+line; side=(h if e>0 else a); sl=line if e>0 else -line
    s=f'{lab}{a}@{h}: model {"%s -%.1f"%(h if m>0 else a,abs(m))} | line {h} {line:+g} | edge {abs(e):.1f} on {side} {sl:+g}'
    if mla: 
        ph=N.cdf(m); imp=lambda x:100/(x+100) if x>0 else -x/(-x+100); pay=lambda x:x/100 if x>0 else 100/-x
        p=ph if e>0 else 1-ph; ml=mlh if e>0 else mla; fh=imp(mlh)/(imp(mla)+imp(mlh)); fm=fh if e>0 else 1-fh
        s+=f' | ML {side} {ml:+d}: model {p:.0%} vs mkt {fm:.0%}, EV(blend) {((p+fm)/2)*pay(ml)-(1-(p+fm)/2):+.1%}'
    print(s); return m,e
import sys
