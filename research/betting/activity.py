import pandas as pd, numpy as np, sqlite3
T=pd.read_csv('/home/claude/data/nb/regular_season_totals_2010_2024.csv',usecols=['SEASON_YEAR','TEAM_ABBREVIATION','TEAM_NAME','GAME_ID','GAME_DATE','MATCHUP','FGA','FGM','FG3A','FG3M','FTA','OREB','TOV','STL','BLK','PTS','PLUS_MINUS'])
T=T[T.SEASON_YEAR>='2014-15'].copy()
O=T[['GAME_ID','TEAM_ABBREVIATION','FGA','FGM','FG3A','FG3M','FTA','OREB','TOV','PTS']].rename(columns=lambda c:'o_'+c if c!='GAME_ID' else c)
X=T.merge(O,on='GAME_ID'); X=X[X.TEAM_ABBREVIATION!=X.o_TEAM_ABBREVIATION]
X['poss']=0.5*((X.FGA+0.44*X.FTA-X.OREB+X.TOV)+(X.o_FGA+0.44*X.o_FTA-X.o_OREB+X.o_TOV))
X['act']=100*(X.STL+X.BLK)/X.poss          # steals+blocks per 100
X['stl']=100*X.STL/X.poss
X['ftov']=100*X.o_TOV/X.poss                # turnovers forced per 100
X['o3ar']=X.o_FG3A/X.o_FGA                  # opp 3PA rate (lower = harder closeouts)
X['oefg']=(X.o_FGM+0.5*X.o_FG3M)/X.o_FGA
X['drtg']=100*X.o_PTS/X.poss
X['net']=100*(X.PTS-X.o_PTS)/X.poss
X['pace']=X.poss
X['date']=pd.to_datetime(X.GAME_DATE); X=X.sort_values(['TEAM_ABBREVIATION','date'])
g=X.groupby(['SEASON_YEAR','TEAM_ABBREVIATION'])
for c in ['act','stl','ftov','o3ar','oefg','drtg','net','pace']:
    s=g[c].shift(1)
    X[c+'_std']=s.groupby([X.SEASON_YEAR,X.TEAM_ABBREVIATION]).transform(lambda v:v.expanding().mean())
    for k in (5,10):
        X[f'{c}_l{k}']=s.groupby([X.SEASON_YEAR,X.TEAM_ABBREVIATION]).transform(lambda v:v.rolling(k).mean())
        X[f'{c}_tr{k}']=X[f'{c}_l{k}']-X[c+'_std']
X['gnum']=g.cumcount()
X['home']=X.MATCHUP.str.contains(' vs. ')
keep=[c for c in X.columns if c.endswith(('_std','_l5','_l10','_tr5','_tr10'))]
H=X[X.home][['GAME_ID','SEASON_YEAR','date','TEAM_NAME','PLUS_MINUS','gnum']+keep]
A=X[~X.home][['GAME_ID','TEAM_NAME','gnum']+keep].rename(columns=lambda c:'a_'+c if c!='GAME_ID' else c)
G=H.merge(A,on='GAME_ID'); G=G[(G.gnum>=15)&(G.a_gnum>=15)].copy()
G['m']=G.PLUS_MINUS
# Z-score each team's activity trend within season so it's comparable
for c in keep:
    if c in G and 'a_'+c in G: G['d_'+c]=G[c]-G['a_'+c]
G.to_pickle('act_games.pkl')
# 1) Does recent activity predict margin beyond season-to-date net rating? (2014-24)
import numpy.linalg as la
def ols(y,Xs,names):
    Xm=np.column_stack([np.ones(len(y))]+Xs); b,*_=la.lstsq(Xm,y,rcond=None); r=y-Xm@b
    se=np.sqrt(np.diag(np.sum(r**2)/(len(y)-Xm.shape[1])*la.inv(Xm.T@Xm)))
    return {n:(round(b[i+1],3),round(b[i+1]/se[i+1],1)) for i,n in enumerate(names)}
base=[G.d_net_std]
print('n games',len(G))
for c in ['act','stl','ftov','o3ar','oefg','drtg','net','pace']:
    for k in (5,10):
        v=G[f'd_{c}_tr{k}']
        print(f'margin ~ season net + {c} trend L{k}:',ols(G.m.values,[G.d_net_std.values,v.values],['season_net',f'{c}_tr{k}']))
