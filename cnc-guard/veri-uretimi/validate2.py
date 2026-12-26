import os
import numpy as np, pandas as pd
from gcode_sim import simulate, bbox_material
B=os.environ.get("MACH3_LOG_DIR","ham_kayitlar").rstrip("/")+"/"
def real(f):
    r=pd.read_csv(B+f,sep=';',encoding='utf-8-sig',low_memory=False)
    fs=r[r.record_type=='fast_sample'].copy(); fs['t']=pd.to_datetime(fs.read_utc); fs['v']=pd.to_numeric(fs.value,errors='coerce')
    w=fs.pivot_table(index='sample_id',columns='address',values='v',aggfunc='first'); w['t']=fs.groupby('sample_id').t.min(); return w.sort_values('t')
def fit(d,w,scale=1.0):
    tr=(w.t-w.t.iloc[0]).dt.total_seconds().values
    X=np.c_[w['OEMDRO:178'],w['OEMDRO:179'],w['OEMDRO:180']]
    best=None
    for off in np.arange(-60,400,0.1):
        ts=tr*scale+off; ok=(ts>=0)&(ts<d['t'][-1]); 
        if ok.sum()<0.8*len(tr): continue
        i=(ts[ok]/0.01).astype(int); P=np.c_[d['x'][i],d['y'][i],d['z'][i]]
        e=np.median(np.linalg.norm(P-X[ok],axis=1))
        if best is None or e<best[0]: best=(e,off)
    return best,tr
for name,f,prog,pz in [('v1.2 Kapak',"Mach3_CSV_v1_2/output/Mach3_20261128T141547961Z_e3f14dcd.csv",'Kapak.txt',[3.4]),
                       ('v1.1 Kapak',"Mach3_CSV/output/Mach3_20261128T130730004Z_33ef638e_Kapak_yenibatch.csv",'Kapak.txt',[3.4]),
                       ('v1.1 Kapak(2)1',"Mach3_CSV/output/Mach3_20261128T125556695Z_5cfe3c16_Kapak (2)1_yenibatchikincidosya.csv",'Kapak_2_1.txt',[3.4])]:
    d=simulate(open(prog,encoding='latin-1').read(),pause_durations=pz)
    w=real(f)
    res=[]
    for sc in [0.98,0.99,1.0,1.01,1.02]:
        (e,off),tr=fit(d,w,sc); res.append((e,sc,off))
    e,sc,off=min(res)
    print(f"{name}: real span {tr[-1]:.1f}s, best time-scale sim/real={sc}, offset {off:.1f}s, median 3D pos err {e:.2f} mm")
