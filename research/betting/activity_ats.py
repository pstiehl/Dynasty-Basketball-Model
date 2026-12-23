import pandas as pd, numpy as np, sqlite3
G=pd.read_pickle('act_games.pkl')
G['TEAM_NAME']=G.TEAM_NAME.replace({'LA Clippers':'Los Angeles Clippers'})
c=sqlite3.connect('/home/claude/data/ks/Data/OddsData.sqlite')
L=pd.concat([pd.read_sql(f'select Date,Home,Away,Spread,Win_Margin from "{t}"',c) for t in ['odds_2022-23_new','odds_2023-24_new']])
L['Spread']=pd.to_numeric(L.Spread,errors='coerce'); L=L.dropna().drop_duplicates(['Date','Home'])
G['Date']=G.date.dt.strftime('%Y-%m-%d')
M=G.merge(L,left_on=['Date','TEAM_NAME'],right_on=['Date','Home'])
M['hc']=M.Win_Margin-M.Spread
print('games with closing lines (2022-24, team has 15+ games):',len(M))
def ats(sig,thr,lab):
    s=M[sig.abs()>=thr]; v=np.sign(sig[sig.abs()>=thr])*s.hc; v=v[v!=0]
    w=(v>0).sum(); l=(v<0).sum(); print(f'{lab:58s} {w}-{l}  {w/(w+l):.1%}  n={w+l}')
    return w,l
for c in ['act','stl','ftov','o3ar','net']:
    for k in (5,10):
        d=M[f'd_{c}_tr{k}']; sd=d.std()
        if c=='o3ar': d=-d   # lower opp 3PA rate = better
        for z in (0.5,1.0,1.5):
            ats(d,z*sd,f'side with better {c} trend L{k}, gap >= {z} SD')
# combined "activity score": z of act + ftov + (-o3ar) trends over last 5
z=lambda s:(s-s.mean())/s.std()
for k in (5,10):
    M[f'combo{k}']=z(M[f'd_act_tr{k}'])+z(M[f'd_ftov_tr{k}'])-z(M[f'd_o3ar_tr{k}'])
    for q in (1.0,2.0,3.0):
        ats(M[f'combo{k}'],q,f'combined activity score L{k}, gap >= {q}')
# by season, the most natural version
for s in sorted(M.SEASON_YEAR.unique()):
    mm=M.SEASON_YEAR==s; d=M.d_act_tr5[mm]; v=np.sign(d)*M.hc[mm]; v=v[(v!=0)&(d.abs()>=d.std())]
    print(s,'act L5 >=1SD',(v>0).sum(),'-',(v<0).sum())
# does the closing line already move with it? regress line on season net + trend
import numpy.linalg as la
X=np.column_stack([np.ones(len(M)),M.d_net_std,M.d_act_tr5,M.d_net_tr10]); b=la.lstsq(X,M.Spread,rcond=None)[0]
print('closing spread ~ season net %.3f, act trend L5 %.3f, net trend L10 %.3f'%tuple(b[1:]))
b2=la.lstsq(X,M.Win_Margin,rcond=None)[0]
print('actual margin  ~ season net %.3f, act trend L5 %.3f, net trend L10 %.3f'%tuple(b2[1:]))
