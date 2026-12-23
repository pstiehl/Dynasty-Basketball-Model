import pandas as pd, numpy as np, sqlite3
c=sqlite3.connect('/home/claude/data/ks/Data/OddsData.sqlite')
out=[]
for tab in ['odds_2022-23_new','odds_2023-24_new','2024-25','odds_2025-26']:
    L=pd.read_sql(f'select Date,Home,Away,Spread,Win_Margin from "{tab}"',c); L['Spread']=pd.to_numeric(L.Spread,errors='coerce'); L=L.dropna().drop_duplicates(['Date','Home']).sort_values('Date')
    L=L[L.Date<str(int(L.Date.min()[:4])+1)+'-04-16']  # regular season only
    hc=(L.Win_Margin-L.Spread); print(tab,len(L),'home ATS',f'{(hc>0).mean():.3f}','corr(spread,margin)',round(np.corrcoef(L.Spread,L.Win_Margin)[0,1],3))
    teams=sorted(set(L.Home)|set(L.Away)); ix={t:i for i,t in enumerate(teams)}
    hist=[]
    for d,g in L.groupby('Date',sort=True):
        if len(hist)>=150:
            H=pd.DataFrame(hist[-1200:]); X=np.zeros((len(H),len(teams)+1))
            for k,(h,a) in enumerate(zip(H.h,H.a)): X[k,ix[h]]=1; X[k,ix[a]]=-1; X[k,-1]=1
            y=np.sign(H.m)*20*np.tanh(np.abs(H.m)/20)
            lam=np.diag([8.0]*len(teams)+[0]); b=np.linalg.solve(X.T@X+lam,X.T@y)
            for r in g.itertuples():
                m=b[ix[r.Home]]-b[ix[r.Away]]+b[-1]
                out.append(dict(season=tab,date=d,model=m,line=r.Spread,margin=r.Win_Margin))
        for r in g.itertuples(): hist.append(dict(h=r.Home,a=r.Away,m=r.Win_Margin))
O=pd.DataFrame(out); O['edge']=O.model-O.line; O['res']=np.sign(O.edge)*np.sign(O.margin-O.line)
O=O[O.res!=0]
O['ae']=O.edge.abs(); O['bucket']=pd.cut(O.ae,[0,1,2,3,4,99],right=False,labels=['0-1','1-2','2-3','3-4','4+'])
print('\nATS of a pure ratings model vs closing line, by |edge| (2022-26 reg season)')
t=O.groupby('bucket',observed=True).res.agg(n='size',win=lambda v:(v>0).mean()); print(t.round(3))
print(O.groupby(['season','bucket'],observed=True).res.apply(lambda v:f'{(v>0).sum()}-{(v<0).sum()}').unstack())
print('MAE model',(O.margin-O.model).abs().mean().round(2),'MAE line',(O.margin-O.line).abs().mean().round(2))
