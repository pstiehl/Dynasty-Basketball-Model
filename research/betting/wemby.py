import pandas as pd, numpy as np, glob, sqlite3
fs=sorted(glob.glob('/home/claude/data/nb/regular_season_box_scores_2010_2024_part_*.csv'))
B=pd.concat([pd.read_csv(f) for f in fs]); B=B[B.season_year=='2023-24']
def mm(s):
    try: a,b=str(s).split(':'); return int(a)+int(b)/60
    except: return 0.0
B['mins']=B.minutes.map(mm)
T71=['Rudy Gobert','Dereck Lively II','Chet Holmgren','Kristaps Porzingis','Brook Lopez','Boban Marjanovic','Bol Bol','Moses Brown','Mark Williams','Jakob Poeltl']
T70=['Walker Kessler','Joel Embiid','Ivica Zubac','Kelly Olynyk','Nikola Vucevic','Daniel Gafford','Jusuf Nurkic','Jarrett Allen','Clint Capela','Myles Turner','Nic Claxton','Jalen Duren','Nikola Jokic','Alperen Sengun','Isaiah Hartenstein','Mitchell Robinson','Deandre Ayton','Bam Adebayo','Domantas Sabonis','Anthony Davis','Jaren Jackson Jr.','Steven Adams','Wendell Carter Jr.','Onyeka Okongwu']
W=B[(B.personName.str.contains('Wembanyama'))&(B.mins>0)].copy()
res=[]
for r in W.itertuples():
    o=B[(B.gameId==r.gameId)&(B.teamTricode!='SAS')]
    tall=o[(o.personName.isin(T71))&(o.mins>=15)]
    seven=o[(o.personName.isin(T71+['Walker Kessler','Joel Embiid','Ivica Zubac','Kelly Olynyk']))&(o.mins>=15)]
    fga,fta=r.fieldGoalsAttempted,r.freeThrowsAttempted
    res.append(dict(date=r.game_date,gid=r.gameId,opp=o.teamTricode.iloc[0],home=' vs. ' in r.matchup,mins=r.mins,pts=r.points,fga=fga,fta=fta,
        fgm=r.fieldGoalsMade,tpa=r.threePointersAttempted,blk=r.blocks,tov=r.turnovers,pm=r.plusMinusPoints,
        tall71=', '.join(tall.personName),tall=len(tall)>0,seven=len(seven)>0))
R=pd.DataFrame(res)
def summ(s,lab):
    ts=s.pts.sum()/(2*(s.fga.sum()+0.44*s.fta.sum()))
    print(f"{lab:38s} n={len(s):2d}  pts/36={36*s.pts.sum()/s.mins.sum():5.1f}  TS={ts:.3f}  FG%={s.fgm.sum()/s.fga.sum():.3f}  3PA share={s.tpa.sum()/s.fga.sum():.2f}  TOV/36={36*s.tov.sum()/s.mins.sum():.1f}  +/-={s.pm.mean():+.1f}")
summ(R,'All 2023-24 games')
summ(R[R.tall],'vs 7-1+ center playing 15+ min')
summ(R[~R.tall],'vs no 7-1+ center')
summ(R[R.seven],'vs any 7-0+ center (15+ min)')
summ(R[~R.seven],'vs no 7-0+ center')
print(R[R.tall][['date','opp','tall71','pts','fgm','fga','pm']].to_string(index=False))
# ATS
c=sqlite3.connect('/home/claude/data/ks/Data/OddsData.sqlite'); L=pd.read_sql('select Date,Home,Away,Spread,Win_Margin from "odds_2023-24_new"',c)
L['Spread']=pd.to_numeric(L.Spread,errors='coerce')
S=L[(L.Home=='San Antonio Spurs')|(L.Away=='San Antonio Spurs')].copy()
S['sas_cov']=np.where(S.Home=='San Antonio Spurs',S.Win_Margin-S.Spread,-(S.Win_Margin-S.Spread))
S['sas_margin_vs_line']=S.sas_cov
R['Date']=pd.to_datetime(R.date).dt.strftime('%Y-%m-%d')
M=R.merge(S[['Date','sas_cov']],on='Date')
for lab,s in [('all Wemby games',M),('vs 7-1+',M[M.tall]),('vs no 7-1+',M[~M.tall]),('vs 7-0+',M[M.seven])]:
    v=s.sas_cov; print(f'SAS ATS {lab:18s} {(v>0).sum()}-{(v<0).sum()}  avg cover margin {v.mean():+.1f}')
R.to_csv('wemby_2324.csv',index=False)
