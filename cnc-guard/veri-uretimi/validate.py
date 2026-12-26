import os
import numpy as np, pandas as pd, time
from gcode_sim import simulate, bbox_material
txt=open('Kapak.txt',encoding='latin-1').read()
t0=time.time()
d=simulate(txt,pause_durations=[3.4])
mat=bbox_material(d); 
d=simulate(txt,pause_durations=[3.4],material=mat,tool_d=8.0)
print('sim time %.1fs, total %.1fs'%(time.time()-t0,d['t'][-1]), 'mat',mat)
sim_first=pd.Series(d['t']).groupby(d['line']).min()
B=os.environ.get("MACH3_LOG_DIR","ham_kayitlar").rstrip("/")+"/"
f=B+"Mach3_CSV_v1_2/output/Mach3_20261128T141547961Z_e3f14dcd.csv"
r=pd.read_csv(f,sep=';',encoding='utf-8-sig',low_memory=False)
fs=r[r.record_type=='fast_sample'].copy(); fs['t']=pd.to_datetime(fs.read_utc); fs['v']=pd.to_numeric(fs.value,errors='coerce')
w=fs.pivot_table(index='sample_id',columns='address',values='v',aggfunc='first'); w['t']=fs.groupby('sample_id').t.min(); w=w.sort_values('t')
# hizala: 20. satirin ilk goruldugu an
real_first=w.groupby('OEMDRO:816').t.min()
common=[l for l in sim_first.index if l in real_first.index and l>=21]; L0=common[0]; print("ref line",L0); ref_r=real_first[L0]; ref_s=sim_first[L0]
cmp=pd.DataFrame({'real':(real_first-ref_r).dt.total_seconds(),'sim':sim_first-ref_s}).dropna()
cmp=cmp[cmp.index>=L0]; cmp['err']=cmp.sim-cmp.real
print(cmp.err.describe()); print('end: real %.1f sim %.1f'%(cmp.real.iloc[-1],cmp.sim.iloc[-1]))
# konum karsilastirmasi: gercek ornek anlarinda sim konumu
rt=(w.t-ref_r).dt.total_seconds().values+ref_s
ok=(rt>=0)&(rt<d['t'][-1])
idx=np.clip((rt[ok]/0.01).astype(int),0,len(d['t'])-1)
for a,col in zip('xyz',['OEMDRO:178','OEMDRO:179','OEMDRO:180']):
    e=d[a][idx]-w[col].values[ok]; print(a,'pos err median %.2f mm, p90 %.2f'%(np.median(np.abs(e)),np.percentile(np.abs(e),90)))
m=d['mrr']; print('MRR mean when cutting %.0f mm3/s, max %.0f, cutting time %.1f s, volume %.0f cm3'%(m[m>0].mean(),m.max(),(m>0).sum()*0.01,m.sum()*0.01/1000))
