import pandas as pd, numpy as np, glob, sqlite3
fs=sorted(glob.glob('/home/claude/data/nb/regular_season_box_scores_2010_2024_part_*.csv'))
B=pd.concat([pd.read_csv(f,usecols=['season_year','game_date','gameId','matchup','teamTricode','teamCity','teamName','personId','personName','minutes','points','fieldGoalsAttempted','freeThrowsAttempted','plusMinusPoints']) for f in fs])
B=B[B.season_year>='2014-15']
def mm(s):
    try: a,b=str(s).split(':'); return int(a)+int(b)/60
    except: return 0.0
B['mins']=B.minutes.map(mm); B['played']=B.mins>0
B=B.sort_values(['game_date','gameId'])
# team game list
TG=B.groupby(['season_year','gameId','game_date','teamTricode','matchup']).size().reset_index()[['season_year','gameId','game_date','teamTricode','matchup']]
TG['gnum']=TG.groupby(['season_year','teamTricode']).cumcount()
rows=[]
for (sy,tm),g in B.groupby(['season_year','teamTricode']):
    games=TG[(TG.season_year==sy)&(TG.teamTricode==tm)].sort_values('game_date')
    gids=games.gameId.tolist()
    P=g.pivot_table(index='gameId',columns='personId',values='mins',aggfunc='sum').reindex(gids).fillna(0)
    PT=g.pivot_table(index='gameId',columns='personId',values='points',aggfunc='sum').reindex(gids).fillna(0)
    cm=P.cumsum().shift(1).fillna(0); cg=(P>0).cumsum().shift(1).fillna(0); cp=PT.cumsum().shift(1).fillna(0)
    n=np.arange(len(gids))
    for i,gid in enumerate(gids):
        if i<10: continue
        mpg=cm.iloc[i]/np.maximum(cg.iloc[i],1); ppg=cp.iloc[i]/np.maximum(cg.iloc[i],1)
        share=cg.iloc[i]/i
        reg=(mpg>=20)&(share>=0.5)          # established rotation regulars, healthy most of season
        # only players still on this team (appeared in one of last 10 team games)
        recent=(P.iloc[max(0,i-10):i]>0).any()
        reg=reg&recent
        out=reg&(P.iloc[i]==0)
        top=ppg[reg].idxmax() if reg.any() else None
        rows.append(dict(season=sy,gid=gid,team=tm,n_out=int(out.sum()),min_out=float(mpg[out].sum()),
            top_out=bool(top is not None and out[top]),top_ppg=float(ppg[top]) if top is not None else 0))
A=pd.DataFrame(rows)
A=A.merge(TG[['gameId','game_date','teamTricode','matchup']],left_on=['gid','team'],right_on=['gameId','teamTricode'])
A['home']=A.matchup.str.contains(' vs. ')
# names
nm=B.drop_duplicates('teamTricode',keep='last').set_index('teamTricode'); 
full={t:(f"{r.teamCity} {r.teamName}") for t,r in nm.iterrows()}; full={k:v.replace('LA Clippers','Los Angeles Clippers') for k,v in full.items()}
full.update({'NOH':'New Orleans Pelicans','NOP':'New Orleans Pelicans','BKN':'Brooklyn Nets','CHA':'Charlotte Hornets','LAC':'Los Angeles Clippers'})
A['tname']=A.team.map(full)
c=sqlite3.connect('/home/claude/data/ks/Data/OddsData.sqlite')
L=[]
for y in range(2014,2023): L.append(pd.read_sql(f'select Date,Home,Away,Spread,Win_Margin from "odds_{y}-{str(y+1)[2:]}_new"',c))
L.append(pd.read_sql('select Date,Home,Away,Spread,Win_Margin from "odds_2023-24_new"',c))
L=pd.concat(L).drop_duplicates(['Date','Home'])
A['Date']=pd.to_datetime(A.game_date).dt.strftime('%Y-%m-%d')
H=A[A.home].merge(L,left_on=['Date','tname'],right_on=['Date','Home'])
W=A[~A.home][['gid','n_out','min_out','top_out','top_ppg','team']].rename(columns=lambda c:'a_'+c if c!='gid' else c)
X=H.merge(W,on='gid'); print('games with lines',len(X), X.season.min(), X.season.max())
X['Spread']=pd.to_numeric(X.Spread,errors='coerce'); X=X.dropna(subset=['Spread']); X['hc']=X.Win_Margin-X.Spread   # >0 home covers
def ats(mask,team_is_home):
    s=X[mask]; v=s.hc if team_is_home else -s.hc; v=v[v!=0]; w=(v>0).sum(); l=(v<0).sum(); return w,l
def rep(lab,fh,fa):
    wh,lh=ats(fh(X),True); wa,la=ats(fa(X),False); w=wh+wa; l=lh+la
    print(f'{lab:55s} {w}-{l}  {w/(w+l):.1%}  n={w+l}')
for k in [0,1,2,3,4]:
    rep(f'team missing exactly {k} regulars' if k<4 else 'team missing 4+ regulars',
        lambda d,k=k:(d.n_out==k) if k<4 else (d.n_out>=4), lambda d,k=k:(d.a_n_out==k) if k<4 else (d.a_n_out>=4))
rep('team missing 3+ regulars',lambda d:d.n_out>=3,lambda d:d.a_n_out>=3)
rep('team missing 3+ regulars, opp missing 0-1',lambda d:(d.n_out>=3)&(d.a_n_out<=1),lambda d:(d.a_n_out>=3)&(d.n_out<=1))
rep('team missing 60+ regular minutes',lambda d:d.min_out>=60,lambda d:d.a_min_out>=60)
rep('top scorer out',lambda d:d.top_out,lambda d:d.a_top_out)
rep('top scorer out (20+ ppg star)',lambda d:d.top_out&(d.top_ppg>=20),lambda d:d.a_top_out&(d.a_top_ppg>=20))
rep('top scorer out (25+ ppg)',lambda d:d.top_out&(d.top_ppg>=25),lambda d:d.a_top_out&(d.a_top_ppg>=25))
rep('top scorer out, team is home',lambda d:d.top_out,lambda d:d.a_top_out&False)
rep('top scorer out, team is away',lambda d:d.top_out&False,lambda d:d.a_top_out)
for s in sorted(X.season.unique()):
    m=X.season==s
    wh,lh=ats((X.n_out>=3)&m,True); wa,la=ats((X.a_n_out>=3)&m,False)
    wh2,lh2=ats((X.top_out)&(X.top_ppg>=20)&m,True); wa2,la2=ats((X.a_top_out)&(X.a_top_ppg>=20)&m,False)
    print(s,'3+ out',wh+wa,'-',lh+la,' | 20ppg star out',wh2+wa2,'-',lh2+la2)
X.to_pickle('absX.pkl')
