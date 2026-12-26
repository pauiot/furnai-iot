#!/usr/bin/env python3
"""Esik belirleme (validation) + degerlendirme (test).

Dedektor, canli servisteki gibi verinin basindan sonuna saniye saniye calistirilir.
1) Esiksiz calistir -> validation'daki NORMAL satirlarin dagilimindan esikleri sec
2) Esiklerle tekrar calistir -> test'te olay bazli tespit, gecikme, yanlis alarm, AUC

Kullanim: python3 ml/calibrate_eval.py --db data/cnc_digital_twin.sqlite --models models --out reports
"""
import argparse, json, os, sqlite3, sys, time
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from guard.detector import Detector  # noqa: E402

RELEVANT = {
    'tool_worn': {'ANORMAL_CALISMA', 'TAKIM_ASINMASI_OLASI'},
    'tool_breakage': {'KESIM_YUKU_YOK_TAKIM_KIRIK_SUPHESI', 'ANORMAL_CALISMA'},
    'spindle_bearing_degradation': {'RULMAN_BOZULMASI_OLASI', 'ANORMAL_CALISMA'},
    'loose_collet_imbalance': {'ANORMAL_CALISMA'},
    'chatter': {'ANORMAL_CALISMA'},
    'vacuum_leak': {'VAKUM_DUSUK', 'ANORMAL_CALISMA'},
    'vacuum_loss_trip': {'VAKUM_DUSUK', 'ANORMAL_CALISMA'},
    'overload_feed_override': {'ANORMAL_CALISMA'},
    'overload_wrong_material': {'ANORMAL_CALISMA'},
    'spindle_cooling_fan_failure': {'SPINDLE_SOGUTMA_SORUNU'},
    'sensor_temperature_stuck': {'SICAKLIK_SENSORU_DONUK'},
    'sensor_vibration_dropout': {'TITRESIM_SENSORU_HATA'},
    'sensor_emi_spikes': {'TITRESIM_SIVRI_TEPE_SUPHESI'},
    'edge_node_offline': {'DUGUM_YENIDEN_BASLADI', 'VERI_BOSLUGU'},
}
SERIOUS = {'ANORMAL_CALISMA', 'KESIM_YUKU_YOK_TAKIM_KIRIK_SUPHESI', 'VAKUM_DUSUK', 'SPINDLE_SOGUTMA_SORUNU', 'RULMAN_BOZULMASI_OLASI'}


def rows(db):
    con = sqlite3.connect(db)
    c = pd.read_sql('SELECT * FROM controller_telemetry ORDER BY ts_ms', con).set_index('ts_ms', drop=False)
    s = pd.read_sql('SELECT * FROM sensor_telemetry ORDER BY ts_ms', con).set_index('ts_ms', drop=False)
    e = pd.read_sql('SELECT ts_ms, event_type, details FROM machine_events ORDER BY ts_ms', con)
    l = pd.read_sql('SELECT ts_ms, split, is_anomaly, anomaly_type, anomaly_event_id, tool_wear, bearing_degradation FROM labels', con).set_index('ts_ms')
    ev = pd.read_sql('SELECT * FROM anomaly_events', con)
    global tools
    tools = pd.read_sql('SELECT * FROM tools', con).set_index('tool_id')
    return c, s, e, l, ev


def run(det, c, s, e):
    ce = c.astype(object).where(pd.notna(c), None).to_dict('index')
    se = s.astype(object).where(pd.notna(s), None).to_dict('index')
    evs = e.to_dict('records')
    k = 0
    out = []
    t0 = time.perf_counter()
    for ts in c.index:
        while k < len(evs) and evs[k]['ts_ms'] <= ts:
            det.on_event(evs[k]); k += 1
        out.append(det.step(ce[ts], se.get(ts)))
    dt = time.perf_counter() - t0
    return out, dt / len(c.index) * 1e6


def pct(a, q):
    a = np.asarray([x for x in a if x is not None and np.isfinite(x)])
    return float(np.percentile(a, q))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', default='data/cnc_digital_twin.sqlite')
    ap.add_argument('--models', default='models')
    ap.add_argument('--out', default='reports')
    ap.add_argument('--backend', default='auto')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    c, s, e, l, ev = rows(a.db)
    tp = os.path.join(a.models, 'thresholds.json')
    if os.path.exists(tp):
        os.remove(tp)

    # 1) esiksiz kosu
    det = Detector(a.models, a.backend)
    r1, us = run(det, c, s, e)
    d1 = pd.DataFrame(r1).set_index('ts_ms').join(l)
    vn = d1[(d1.split == 'validation') & (d1.is_anomaly == 0)]
    trn = d1[(d1.split == 'train') & (d1.is_anomaly == 0)]
    cutn = vn[vn.in_cut]
    thr = dict(
        ae_warn=pct(cutn.ae_score_ema, 99.5),
        temp_resid_warn_c=pct(pd.concat([trn, vn]).temp_resid_c, 99.5) + 1.0,
        tool_ratio_warn=pct(pd.concat([trn, vn]).tool_load_ratio, 99.0),
        bearing_ratio_warn=pct(pd.concat([trn, vn]).bearing_ratio, 99.9) * 1.15,
        vacuum_warn_kpa=-60.0,
    )
    thr['ae_crit'] = thr['ae_warn'] * 3
    thr['temp_resid_crit_c'] = thr['temp_resid_warn_c'] + 5
    thr['bearing_ratio_crit'] = thr['bearing_ratio_warn'] * 3
    thr = {k: round(v, 4) for k, v in thr.items()}
    json.dump(thr, open(tp, 'w'), indent=1)
    print('esikler:', thr, flush=True)

    # 2) esikli kosu
    det = Detector(a.models, a.backend)
    r2, us = run(det, c, s, e)
    d = pd.DataFrame(r2).set_index('ts_ms').join(l)
    d['alarm_types'] = d.alarms.apply(lambda x: {z['tip'] for z in x})

    rep = dict(backend=det.ae.backend, us_per_step_pc=round(us, 1), thresholds=thr, splits={})
    from sklearn.metrics import roc_auc_score
    for sp in ('validation', 'test'):
        x = d[d.split == sp]
        cut = x[x.in_cut & x.ae_score_ema.notna()]
        y = (cut.is_anomaly == 1).astype(int)
        auc = float(roc_auc_score(y, cut.ae_score_ema)) if y.nunique() == 2 else None
        # olay bazli
        evs = ev[(ev.start_ms >= x.index.min()) & (ev.start_ms <= x.index.max())]
        det_rows = []
        for _, E in evs.iterrows():
            rel = RELEVANT.get(E.anomaly_type, set())
            w = x[(x.index >= E.start_ms) & (x.index <= E.end_ms + 120_000)]
            hit = w[w.alarm_types.apply(lambda s_: bool(s_ & rel))]
            first = int(hit.index.min()) if len(hit) else None
            lead = None
            if E.anomaly_type in ('spindle_bearing_degradation', 'tool_worn'):  # saglik gostergesi etiketten once uyardi mi?
                ind = 'RULMAN_BOZULMASI_OLASI' if E.anomaly_type.startswith('spindle') else 'TAKIM_ASINMASI_OLASI'
                p = json.loads(E.params) if isinstance(E.params, str) else {}
                lo = E.start_ms - 3 * 86400_000
                if 'tool_id' in p:
                    lo = max(lo, int(pd.Timestamp(tools.loc[p['tool_id'], 'installed_utc']).value // 10**6))
                pre = d[(d.index < E.start_ms) & (d.index >= lo)]
                pre = pre[pre.alarm_types.apply(lambda s_: ind in s_)]
                if len(pre):
                    lead = round((E.start_ms - pre.index.min()) / 3600_000, 2)
            det_rows.append(dict(event_id=int(E.event_id), tip=E.anomaly_type, kategori=E.category, baslangic=E.start_utc,
                                 tespit=first is not None, gecikme_s=None if first is None else round((first - E.start_ms) / 1000, 1),
                                 etiketten_once_saat=lead))
        # alarm baslangiclari: etiketli anomali disindakileri ikiye ayir
        #   erken_uyari: etiket yok ama yer gercegi bozulma basladigini soyluyor (rulman >= 0.1 veya takim asinmasi >= 0.75)
        #   yanlis_alarm: makine gercekten saglikli
        fa = 0; early = 0; fa_types = {}
        days = x.index.map(lambda t: pd.Timestamp(t, unit='ms').date()).nunique()
        prev = set(); prev_ts = None
        for ts, row in x.iterrows():
            if prev_ts is not None and ts - prev_ts > 60_000:
                prev = set()  # uzun bosluk (gece): yeni gun
            cur = row.alarm_types & SERIOUS
            new = cur - prev
            if new and row.is_anomaly == 0 and pd.isna(row.anomaly_type):
                degr = (row.bearing_degradation or 0) >= 0.1 or (row.tool_wear if pd.notna(row.tool_wear) else 0) >= 0.75
                if degr:
                    early += len(new)
                else:
                    fa += len(new)
                    for n in new:
                        fa_types[n] = fa_types.get(n, 0) + 1
            prev = cur; prev_ts = ts
        rep['splits'][sp] = dict(ae_auc_kesim=auc, olaylar=det_rows, yanlis_alarm_toplam=fa, yanlis_alarm_tipleri=fa_types, erken_uyari_toplam=early, gun=int(days),
                                 yanlis_alarm_gun_basina=round(fa / max(days, 1), 2),
                                 tespit_orani=round(np.mean([r['tespit'] for r in det_rows]), 3) if det_rows else None)
        # saglik gostergeleri ile yer gercegi iliskisi
        g = x[x.in_cut & x.tool_load_ratio.notna() & x.tool_wear.notna()]
        b = x[x.bearing_ratio.notna()]
        rep['splits'][sp]['korelasyon'] = dict(
            takim_gostergesi_vs_gercek_asinma=round(float(np.corrcoef(g.tool_load_ratio, g.tool_wear)[0, 1]), 3) if len(g) > 100 else None,
            rulman_gostergesi_vs_gercek_bozulma=round(float(np.corrcoef(b.bearing_ratio, b.bearing_degradation)[0, 1]), 3) if len(b) > 100 and b.bearing_degradation.std() > 0 else None)
    json.dump(rep, open(os.path.join(a.out, 'eval_report.json'), 'w'), indent=1, ensure_ascii=False, default=str)
    keep = ['ts_utc', 'job_id', 'program_id', 'state', 'in_cut', 'ae_score', 'ae_score_ema', 'temp_resid_c', 'tool_load_ratio', 'bearing_ratio', 'level']
    out = d[keep + ['split', 'is_anomaly', 'anomaly_type', 'tool_wear', 'bearing_degradation']].copy()
    out['alarms'] = d.alarm_types.apply(lambda z: ','.join(sorted(z)))
    out.reset_index().to_csv(os.path.join(a.out, 'detector_output.csv.gz'), index=False, compression='gzip')
    for sp in ('validation', 'test'):
        R = rep['splits'][sp]
        print(f"\n== {sp}: AE AUC (kesim) {R['ae_auc_kesim']:.3f} | olay tespit orani {R['tespit_orani']} | yanlis alarm {R['yanlis_alarm_toplam']} ({R['yanlis_alarm_gun_basina']}/gun) {R['yanlis_alarm_tipleri']} | erken uyari {R['erken_uyari_toplam']} | {R['korelasyon']}")
        for o in R['olaylar']:
            print(f"   {o['event_id']:3d} {o['tip']:30s} tespit={o['tespit']!s:5s} gecikme={o['gecikme_s']} s  once={o['etiketten_once_saat']} sa")
    print(f"\nbackend {det.ae.backend}, adim basina {us:.0f} us (PC)")


if __name__ == '__main__':
    main()
