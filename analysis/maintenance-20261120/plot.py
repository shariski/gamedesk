"""Plot already computed observations; does not read or modify raw recordings."""
import datetime as dt
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

OUT = Path(__file__).resolve().parent
data = json.loads((OUT/'comparison.json').read_text())
matches = [m for m in data['matches'] if m['start_local'] >= '2026-11-16']
before = [m for m in matches if m['phase']=='before']
after = [m for m in matches if m['phase']=='after']
latest = after[-4:]
colors = {'Google Cloud': '#3678bf', 'Amazon Web Services': '#d48a28', 'AWS Global Accelerator': '#8d65c5'}
plt.rcParams.update({'font.family':'DejaVu Sans', 'font.size':10, 'axes.spines.top':False,'axes.spines.right':False})
fig, axes = plt.subplots(1,2, figsize=(12,5.7),gridspec_kw={'width_ratios':[1.35,1]})
ax=axes[0]
for i,m in enumerate(matches):
    kind = 'AWS Global Accelerator' if m['accelerator'] else m['provider']
    ax.scatter(i,m['central']['gap_max_ms']['100'],c=colors[kind],s=46,edgecolors='white',linewidths=.6,zorder=3)
ax.axvline(len(before)-.5,color='#555',ls='--',lw=1)
ax.axvspan(len(matches)-4-.5,len(matches)-.5,color='#4c997d',alpha=.10)
ax.axhline(50,color='#aaa',ls=':',lw=1)
ax.text(len(before)-1,145,'Maintenance\n19 Nov, 17:00 WIB',ha='right',va='top',fontsize=8,color='#555')
ax.text(len(matches)-2.4,145,'Latest 4',ha='center',va='top',fontsize=8,color='#2b785e')
day_starts={}
for i,m in enumerate(matches):
    day_starts.setdefault(m['start_local'][:10],i)
ax.set_xticks(list(day_starts.values()),[dt.date.fromisoformat(d).strftime('%d %b') for d in day_starts])
ax.set(xlim=(-1,len(matches)),ylim=(0,155),ylabel='Largest incoming packet gap (ms)',xlabel='Detected matches in chronological order; spacing is by match',title='Four latest matches have no gap above 50 ms')
ax.grid(axis='y',alpha=.2)
for label,color in colors.items():
    ax.scatter([],[],c=color,label=label,s=35)
ax.legend(loc='lower left',fontsize=8,framealpha=.95)

ax=axes[1]
sets=[('16–18 Nov',before),('After maintenance',after),('Latest 4',latest)]
for i,(label,ms) in enumerate(sets):
    vals=[m['central']['gap_max_ms']['100'] for m in ms]
    spread=[i+(j-(len(ms)-1)/2)*min(.025,.5/max(1,len(ms))) for j in range(len(ms))]
    for x,m,v in zip(spread,ms,vals):
        kind='AWS Global Accelerator' if m['accelerator'] else m['provider']
        ax.scatter(x,v,c=colors[kind],s=36,alpha=.8)
    med=sorted(vals)[len(vals)//2] if len(vals)%2 else sum(sorted(vals)[len(vals)//2-1:len(vals)//2+1])/2
    ax.plot([i-.26,i+.26],[med,med],c='#252525',lw=2)
    ax.text(i,151,f'n = {len(ms)}',ha='center',fontsize=9)
ax.set_xticks(range(3),['16–18 Nov','19–20 Nov\nafter maintenance','20 Nov\nlatest 4'])
ax.set(ylim=(0,160),ylabel='Largest incoming packet gap per match (ms)',title='Improvement varies by server connection')
ax.grid(axis='y',alpha=.2)
fig.suptitle('eFootball desktop: fewer packet delivery spikes in recent matches',fontsize=15,fontweight='bold',y=.98)
fig.text(.5,.045,'Both panels trim the first and last 45 seconds of each detected connection. Dots = matches; black lines = medians.\nPacket gaps are not ping, packet loss, or measured input delay. Different endpoints and opponents limit causal conclusions.',ha='center',fontsize=8.5,color='#555')
fig.tight_layout(rect=(0,.12,1,.94))
fig.savefig(OUT/'comparison.png',dpi=180)
fig.savefig(OUT/'comparison.pdf')
