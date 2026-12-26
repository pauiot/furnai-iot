import sqlite3,pandas as pd,numpy as np,sys
from sklearn.ensemble import IsolationForest
from sklearn.metrics import roc_auc_score
from sklearn.preprocessing import StandardScaler
db=sys.argv[1] if len(sys.argv)>1 else 'cnc_digital_twin.sqlite'
c=sqlite3.connect(db)
f=pd.read_sql("select * from v_ml_cutting",c)
F=['spindle_load_pct','spindle_power_kw','spindle_current_a','spindle_temp_rise_c','vacuum_kpa','vib_rms_g','vib_peak_g','vib_crest','vib_kurtosis',
   'vib_band_10_250_g','vib_band_250_750_g','vib_band_750_1500_g','vib_band_1500_3200_g','vib_centroid_hz','vib_1x_g','spindle_cmd_rpm','feed_cmd_mm_min']
f=f.dropna(subset=F)
tr=f[(f.split=='train')&(f.is_anomaly==0)]
sc=StandardScaler().fit(tr[F]); m=IsolationForest(n_estimators=200,random_state=0).fit(sc.transform(tr[F]))
for sp in ['validation','test']:
    te=f[f.split==sp]; s=-m.score_samples(sc.transform(te[F]))
    print(sp,'genel AUC %.3f'%roc_auc_score(te.is_anomaly,s), 'n',len(te),'anom %.1f%%'%(100*te.is_anomaly.mean()))
    for t,g in te.groupby(te.anomaly_type.fillna('normal')):
        if t=='normal': continue
        mask=(te.anomaly_type.fillna('normal')==t)|(te.is_anomaly==0)
        print('   %-30s n=%5d AUC=%.3f'%(t,len(g),roc_auc_score(te.is_anomaly[mask],s[mask.values])))
