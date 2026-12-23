import pandas as pd, numpy as np
from math import erf,sqrt
Phi=lambda x:0.5*(1+erf(x/sqrt(2)))
R=pd.read_csv('/mnt/user-data/outputs/nba_model/retro_dec2_7.csv')
rows=[]
for r in R.itertuples():
    a,h=r.game.split(' @ '); ap,hp=[int(x.split()[-1]) if i==0 else int(x.split()[1]) for i,x in enumerate(r.final.split('-'))]
    rows.append(dict(date='2026-'+r.date,away=a,home=h,home_line=r.line_home,model_home=r.model_home,away_pts=ap,home_pts=hp,ml_side=None,kind='retro'))
L=pd.DataFrame(rows)
# replace Dec 5 with the real run
L=L[L.date!='2026-12-05']
add=[('2026-12-05','BOS','DET',5.5,2.0,117,103,None,'real'),('2026-12-05','MEM','POR',-4.0,5.0,102,88,None,'real'),
('2026-12-08','SAS','MEM',9.5,-6.3,109,91,312,'real'),
('2026-12-10','OKC','PHX',3.5,-1.0,123,104,146,'real'),('2026-12-10','MIN','SAC',10.5,-6.3,106,109,None,'real'),
('2026-12-10','UTA','LAL',-6.5,9.0,120,119,None,'real'),('2026-12-10','DEN','GSW',1.5,-3.4,117,142,None,'real'),
('2026-12-10','HOU','LAC',9.5,-8.1,127,113,None,'real'),
('2026-12-19','POR','CHA',4.5,-8.7,119,108,-172,'real'),('2026-12-19','ORL','ATL',-4.5,0.6,91,99,172,'real'),
('2026-12-19','CHI','DAL',-6.5,7.6,107,128,-205,'real'),('2026-12-19','LAL','DEN',-5.5,5.8,114,106,None,'real')]
L=pd.concat([L,pd.DataFrame(add,columns=L.columns)],ignore_index=True)
L['edge']=(L.model_home+L.home_line).round(1)
L['side_home']=L.edge>0
L['side']=np.where(L.side_home,L.home,L.away)
L['side_line']=np.where(L.side_home,L.home_line,-L.home_line)
mar=L.home_pts-L.away_pts
cov=mar+L.home_line
L['ats']=np.where(cov==0,'P',np.where((cov>0)==L.side_home,'W','L'))
L['su']=np.where((mar>0)==L.side_home,'W','L')
# moneyline price: actual where known, else estimated from the spread (SD 13, ~4.5% vig)
def est(spread_side):
    p=Phi(-spread_side/13.0)  # win prob of side; spread_side negative = favorite
    p2=min(0.97,p+0.0225)
    return round(-100*p2/(1-p2)) if p2>=0.5 else round(100*(1-p2)/p2)
L['ml']=[m if pd.notna(m) else est(s) for m,s in zip(L.ml_side,L.side_line)]
L.loc[L.ml_side.notna()&~L.side_home & False,'ml']=L.ml  # (actual prices recorded for the model side)
def ml_units(price,res):
    if res=='L': return -1.0
    return price/100 if price>0 else 100/abs(price)
L['ml_u']=[ml_units(p,r) for p,r in zip(L.ml,L.su)]
L['ats_u']=np.where(L.ats=='W',0.909,np.where(L.ats=='L',-1.0,0))
L['abs_edge']=L.edge.abs()
L['bucket']=pd.cut(L.abs_edge,[0,1,2,3,4,99],right=False,labels=['0-1','1-2','2-3','3-4','4+'])
L.to_csv('/mnt/user-data/outputs/nba_model/ledger.csv',index=False)
pd.set_option('display.width',200)
print(L[['date','away','home','home_line','model_home','side','side_line','away_pts','home_pts','ats','su','ml','ml_u']].to_string(index=False))
def summ(s,lab):
    w=(s.ats=='W').sum(); l=(s.ats=='L').sum(); sw=(s.su=='W').sum(); sl=(s.su=='L').sum()
    print(f'{lab:12s} ATS {w}-{l} {s.ats_u.sum():+.1f}u | ML {sw}-{sl} {s.ml_u.sum():+.1f}u (n={len(s)})')
summ(L,'all')
for b in ['0-1','1-2','2-3','3-4','4+']: summ(L[L.bucket==b],b)
summ(L[L.abs_edge<2],'under 2'); summ(L[L.abs_edge>=2],'2+')
