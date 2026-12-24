exec(open('trades.py').read().split('if __name__')[0])
from datetime import date
key=('2023','DAL'); gl=TG[key]
D=date(2024,2,10)
names={}
for g in G:
    for t,b in g['box'].items():
        for pid,(nm,m,p) in b.items(): names[pid]=nm
# DAL regulars
from collections import Counter
cnt=Counter(); 
for x in gl: cnt.update(x['played'])
regs=[pid for pid,c in cnt.items() if c>=40]
star={'Luka Dončić','Kyrie Irving','P.J. Washington','Daniel Gafford','Dereck Lively II','Derrick Jones Jr.','Josh Green','Tim Hardaway Jr.'}
after=[x for x in gl if x['date']>=D]; before=[x for x in gl if x['date']<D]
def r(gs): v=[x['cover'] for x in gs if x['cover'] is not None]; return sum(c>0 for c in v),sum(c<0 for c in v)
print('before',r(before),'after',r(after),'| margin before %.1f after %.1f'%(sum(x['margin'] for x in before)/len(before),sum(x['margin'] for x in after)/len(after)))
prev=None
for x in after:
    out=[names[p] for p in regs if p not in x['played'] and names[p] in star]
    b2b = prev is not None and (x['date']-prev).days==1; prev=x['date']
    tag='COVER' if x['cover']>0 else ('push' if x['cover']==0 else 'MISS ')
    print(x['date'], ('vs ' if x['home'] else '@ ')+x['opp'], f"line {x['line']:+5.1f} margin {x['margin']:+4d} {tag}", 'B2B' if b2b else '   ', 'out: '+', '.join(out) if out else '')
