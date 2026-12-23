"""Run one day's slate.  Usage: python3 slate.py slates/YYYY-MM-DD.csv
Input columns: away,home,home_line,total,away_w,away_l,home_w,home_l,away_inj,home_inj,rest_home,ml_home,ml_away,hold,note
  home_line : home spread (negative = home favored)       away_inj/home_inj : injury cost in points (see HANDOFF.md)
  rest_home : + favors home (e.g. +1.6 if AWAY is on a back-to-back, -1.6 if HOME is)
  hold      : text if a questionable star decides the edge -> play becomes WAIT
Writes data/pending.csv (overwrites; grade the previous pending first!)."""
import os, sys, pandas as pd, numpy as np
from math import erf, sqrt
D = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')
PROXY = pd.read_csv(os.path.join(D, 'proxy_ratings.csv'), index_col=0).iloc[:, 0]
HCA, B2B, SHRINK, SHRINK_AT, SD = 1.63, 1.6, 0.45, 9.0, 12.5
Phi = lambda x: 0.5 * (1 + erf(x / sqrt(2)))

def rating(team, w, l):
    rec = (w / (w + l) * 82 - 41) / 2.7          # win% -> point-diff scale
    return 0.5 * PROXY[team] + 0.5 * 0.7 * rec

def play_label(edge, side, hold):
    if hold: return f'WAIT: {side} ({hold})'
    if edge >= 4: return f'{side} half'
    if edge >= 2: return f'{side} 1u'
    return f'lean {side}'

def run(path):
    date = os.path.basename(path).replace('.csv', '')
    S = pd.read_csv(path).fillna({'hold': '', 'note': ''})
    out, pend = [], []
    for r in S.itertuples():
        m = rating(r.home, r.home_w, r.home_l) - rating(r.away, r.away_w, r.away_l) + HCA - r.home_inj + r.away_inj + r.rest_home
        if abs(m) >= SHRINK_AT: m -= np.sign(m) * SHRINK
        e = m + r.home_line
        side = f'{r.home} {r.home_line:+g}' if e > 0 else f'{r.away} {-r.home_line:+g}'
        p_side = Phi(m / SD) if e > 0 else 1 - Phi(m / SD)
        lab = play_label(abs(e), side, r.hold)
        out.append(dict(game=f'{r.away} @ {r.home}', model=f'{r.home if m > 0 else r.away} -{abs(m):.1f}',
                        proj=f'{r.away} {(r.total - m) / 2:.0f}-{r.home} {(r.total + m) / 2:.0f}',
                        line=f'{r.home} {r.home_line:+g}', edge=round(abs(e), 1), win_prob=round(p_side, 2), play=lab))
        mls = r.ml_home if e > 0 else r.ml_away
        pend.append(dict(date=date, away=r.away, home=r.home, home_line=r.home_line, model_home=round(m, 1),
                         ml_side=mls if pd.notna(mls) else '', kind='real', play=lab))
    T = pd.DataFrame(out).sort_values('edge', ascending=False)
    pd.set_option('display.width', 250); print(T.to_string(index=False))
    pd.DataFrame(pend).to_csv(os.path.join(D, 'pending.csv'), index=False)
    print(f'\nwrote data/pending.csv ({len(pend)} games)')

if __name__ == '__main__':
    run(sys.argv[1])
