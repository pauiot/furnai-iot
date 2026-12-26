"""Gercek Mach3 kayitlarini okur: ham uzun tablo + 1 Hz gercek is pencereleri."""
import numpy as np, pandas as pd, glob, os
from datetime import timedelta
from gcode_sim import simulate, DT

UPL = os.environ.get("MACH3_LOG_DIR", "ham_kayitlar").rstrip("/") + "/"   # Mach3 ham kayit klasoru
COLLECTOR = [
    ("Mach3_CSV/output/Mach3_20261128T124824632Z_773e273f_Kapak (2)1_ilkbatch.csv", "PRG-KAPAK2", "v1.0"),
    ("Mach3_CSV/output/Mach3_20261128T125457163Z_1d65e91b_Kapak (2)1_yenibatchilkdosya.csv", "PRG-KAPAK2", "v1.1"),
    ("Mach3_CSV/output/Mach3_20261128T125556695Z_5cfe3c16_Kapak (2)1_yenibatchikincidosya.csv", "PRG-KAPAK2", "v1.1"),
    ("Mach3_CSV/output/Mach3_20261128T130730004Z_33ef638e_Kapak_yenibatch.csv", "PRG-KAPAK", "v1.1"),
    ("Mach3_CSV_v1_2/output/Mach3_20261128T141547961Z_e3f14dcd.csv", "PRG-KAPAK", "v1.2"),
]
VBS = ["mach3_test_log_döner_ilklog.csv", "mach3_test_log_döner_ikincilog.csv", "mach3_test_log_Kapak.csv", "mach3_test_log_Kapak (2)1.csv"]
VBS_DIR = UPL + "Claude Log Kayıt/kesif_log_files/"


def read_collector(f):
    r = pd.read_csv(UPL + f, sep=';', encoding='utf-8-sig', low_memory=False, dtype=str)
    return r


def raw_tables():
    """ham uzun tablo: sadece fast_sample + metadata/state/event satirlari (tarama satirlari haric)."""
    rows = []
    for f, prog, ver in COLLECTOR:
        r = read_collector(f)
        keep = r[r.record_type.isin(['fast_sample', 'metadata', 'state'])].copy()
        keep['source_file'] = os.path.basename(f)
        keep['collector_version'] = ver
        rows.append(keep)
    col = pd.concat(rows, ignore_index=True)
    vb = []
    for f in VBS:
        d = pd.read_csv(VBS_DIR + f, sep=';', encoding='latin-1', dtype=str)
        d.columns = ['local_time', 'file', 'X', 'Y', 'Z', 'feed', 'S', 'moving']
        t = pd.to_datetime(d.local_time, format='%d.%m.%Y %H:%M:%S') - timedelta(hours=3)
        d['ts_utc'] = t.dt.strftime('%Y-%m-%dT%H:%M:%S.000Z')
        d['source_file'] = f
        d['file'] = d['file'].str.replace('ý', 'ı')
        for c in ['X', 'Y', 'Z', 'feed', 'S']:
            d[c] = pd.to_numeric(d[c].str.replace(',', '.'), errors='coerce')
        d['moving'] = (d.moving == 'EVET').astype(int)
        vb.append(d)
    return col, pd.concat(vb, ignore_index=True)


def wide(r):
    fs = r[r.record_type == 'fast_sample'].copy()
    fs['t'] = pd.to_datetime(fs.read_utc)
    fs['v'] = pd.to_numeric(fs.value, errors='coerce')
    w = fs.pivot_table(index='sample_id', columns='address', values='v', aggfunc='first')
    w['t'] = fs.groupby('sample_id').t.min()
    return w.sort_values('t').reset_index(drop=True)


def fit_offset(d, tr, X):
    best = None
    for off in np.arange(-80, 420, 0.1):
        ts = tr + off
        ok = (ts >= 0) & (ts < d['t'][-1])
        if ok.sum() < 0.8 * len(tr):
            continue
        i = (ts[ok] / DT).astype(int)
        e = np.median(np.linalg.norm(np.c_[d['x'][i], d['y'][i], d['z'][i]] - X[ok], axis=1))
        if best is None or e < best[0]:
            best = (e, off)
    return best


def real_jobs(P):
    """Gercek is pencereleri -> 1 Hz satirlar (kontrolcu degerleri gercek, MRR/rpm sim hizalamadan)."""
    out = []
    specs = []
    for f, prog, ver in COLLECTOR:
        w = wide(read_collector(f))
        if len(w) < 20:
            continue
        specs.append(dict(kind='collector', file=os.path.basename(f), prog=prog, ver=ver, w=w))
    d = pd.read_csv(VBS_DIR + "mach3_test_log_döner_ikincilog.csv", sep=';', encoding='latin-1', dtype=str)
    d.columns = ['local_time', 'file', 'X', 'Y', 'Z', 'feed', 'S', 'moving']
    for c in ['X', 'Y', 'Z', 'feed', 'S']:
        d[c] = pd.to_numeric(d[c].str.replace(',', '.'), errors='coerce')
    d['t'] = pd.to_datetime(d.local_time, format='%d.%m.%Y %H:%M:%S').dt.tz_localize('UTC') - timedelta(hours=3)
    d['moving'] = (d.moving == 'EVET').astype(int)
    specs.append(dict(kind='vbs', file="mach3_test_log_döner_ikincilog.csv", prog='PRG-DONER', ver='vbs', w=d))
    for s in specs:
        p = P[s['prog']]
        w = s['w']
        dsim = simulate(p['text'], [3.4 if s['prog'] != 'PRG-DONER' else 20.0], material=p['mat'], tool_d=p['tool_d'], grid=0.5)
        if s['kind'] == 'collector':
            X = np.c_[w['OEMDRO:178'], w['OEMDRO:179'], w['OEMDRO:180']]
        else:
            X = w[['X', 'Y', 'Z']].values
        t0 = w.t.iloc[0]
        tr = (w.t - t0).dt.total_seconds().values
        err, off = fit_offset(dsim, tr, X)
        s['fit_err_mm'] = float(err); s['offset_s'] = float(off)
        # tam saniye izgarasi
        ts0 = int(np.ceil(t0.timestamp())); ts1 = int(np.floor(w.t.iloc[-1].timestamp()))
        grid = np.arange(ts0, ts1 + 1)
        wt = w.t.apply(lambda x: x.timestamp()).values
        j = np.searchsorted(wt, grid, side='right') - 1  # son gercek ornek (ileri doldurma)
        rr = {}
        if s['kind'] == 'collector':
            m = {'line': 'OEMDRO:816', 'x': 'OEMDRO:178', 'y': 'OEMDRO:179', 'z': 'OEMDRO:180', 'vx': 'OEMDRO:806', 'vy': 'OEMDRO:807',
                 'vz': 'OEMDRO:808', 'vcv': 'OEMDRO:813', 'feed': 'OEMDRO:818', 'S': 'OEMDRO:817', 'moving': 'API:IsMoving',
                 'mx': 'API:GetABSPosition:0', 'my': 'API:GetABSPosition:1', 'mz': 'API:GetABSPosition:2'}
            for k, c in m.items():
                rr[k] = w[c].values[j]
        else:
            for k, c in {'x': 'X', 'y': 'Y', 'z': 'Z', 'feed': 'feed', 'S': 'S', 'moving': 'moving'}.items():
                rr[k] = w[c].values[j]
            for k in ('line', 'vx', 'vy', 'vz', 'vcv', 'mx', 'my', 'mz'):
                rr[k] = np.full(len(grid), np.nan)
        # sim indeksleri
        el = grid - t0.timestamp() + off
        iend = np.clip((el / DT).astype(int), 100, len(dsim['t']) - 1)
        rr['rpm'] = np.array([dsim['rpm'][i - 100:i].mean() for i in iend])
        rr['mrr'] = np.array([dsim['mrr'][i - 100:i].mean() for i in iend])
        rr['zmin'] = np.array([dsim['z'][i - 100:i].min() for i in iend])
        st = np.array([dsim['state'][i] for i in iend])
        rr['state'] = np.where(st == 'PAUSE', 'PAUSE', 'RUN')
        rr['ts'] = grid
        s['rows'] = rr
        out.append(s)
        print(f"  gercek: {s['file'][:45]:45s} {len(grid)} s, hizalama hatasi {err:.2f} mm, ofset {off:.1f} s", flush=True)
    return out
