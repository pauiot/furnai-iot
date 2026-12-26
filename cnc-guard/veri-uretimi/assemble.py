"""Sinyalleri hesaplar, etiketleri uretir ve SQLite'a yazar."""
import sys, os, json, math, sqlite3, zlib, glob
import numpy as np, pandas as pd
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(__file__))
import gen_dataset as G
import vibration as V
import real_data as R

OUT = sys.argv[1] if len(sys.argv) > 1 else "cnc_digital_twin.sqlite"
BOSCH = os.environ.get("BOSCH_DIR", "bosch")   # istege bagli dis veri
# Paylasmadan once ham kayitlardan silinecek kullanici ve bilgisayar adi
GIZLI_KULLANICI = os.environ.get("GIZLI_KULLANICI", "\0")
GIZLI_BILGISAYAR = os.environ.get("GIZLI_BILGISAYAR", "\0")
rng = np.random.default_rng(G.SEED + 1)
SQ3 = math.sqrt(3)


def iso_s(ts):
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')


def lin(t, t0, t1):
    return np.clip((t - t0) / (t1 - t0), 0, 1)


def main():
    print('1) programlar', flush=True)
    P = G.load_programs()
    print('2) uretim plani', flush=True)
    TL, jobs, tools, events, maint, anomalies, job_mods, plan, bear, chatter_days = G.build(P)
    print('3) gercek kayitlar', flush=True)
    real = R.real_jobs(P)
    # 28 Kasim: gercek pencereler (gizli bos zaman sicaklik modeli icin)
    day0, day1 = G.local(2026, 11, 28, 15, 20), G.local(2026, 11, 28, 17, 25)
    real = sorted(real, key=lambda s: s['rows']['ts'][0])
    t = day0
    tool_d8 = [tt for tt in tools if tt['kind'] == 'D8'][-1]
    tool_d6 = [tt for tt in tools if tt['kind'] == 'D6'][-1]
    for s in real:
        rr = s['rows']
        TL.add(t, rr['ts'][0] - t, emit=0)
        jid = len(jobs)
        n = len(rr['ts'])
        TL.add(rr['ts'][0], n, state=rr['state'], job=jid, prog=s['prog'], line=np.nan_to_num(rr['line'], nan=-1), x=rr['x'], y=rr['y'], z=rr['z'],
               vx=np.nan_to_num(rr['vx'], nan=-1), vy=np.nan_to_num(rr['vy'], nan=-1), vz=np.nan_to_num(rr['vz'], nan=-1),
               vcv=np.nan_to_num(rr['vcv'], nan=-1), feed=rr['feed'], ovr=100, S=rr['S'], moving=rr['moving'], rpm=rr['rpm'],
               mrr=rr['mrr'], zmin=rr['zmin'], pump=1, emit=1, src='real_mach3_collector' if s['kind'] == 'collector' else 'real_mach3_vbs_logger')
        s['mach'] = (rr['mx'], rr['my'], rr['mz'])
        tl = tool_d6 if s['prog'] == 'PRG-DONER' else tool_d8
        jobs.append(dict(idx=jid, day=28, prog=s['prog'], start=int(rr['ts'][0]), end=int(rr['ts'][-1]) + 1, n=n, status='observed_partial',
                         tool_id=tl['tool_id'], special=None, tool_change=False, pause_s=None, ovr=1.0, hold=None, density=1.0,
                         quality='unknown', defect=None, vol_cm3=float(rr['mrr'].sum() / 1000), real=s))
        events.append(dict(ts=int(rr['ts'][0]), event_type='REAL_RECORDING_START', job=jid, details=dict(file=s['file'], fit_err_mm=round(s['fit_err_mm'], 2), sim_offset_s=round(s['offset_s'], 1))))
        events.append(dict(ts=int(rr['ts'][-1]), event_type='REAL_RECORDING_END', job=jid, details=dict(file=s['file'])))
        t = int(rr['ts'][-1]) + 1
    TL.add(t, day1 - t, emit=0)

    df = TL.frame().sort_values('ts').reset_index(drop=True)
    N = len(df)
    ts = df.ts.values.astype(np.int64)
    print(f'   {N} saniye', flush=True)
    job = df.job.values
    jdf = pd.DataFrame(jobs).set_index('idx')

    # ---------------------------------------------------------------- takim ve asinma
    tool_by_id = {tt['tool_id']: tt for tt in tools}
    vol_tool = {tt['tool_id']: 0.0 for tt in tools}
    wear = np.zeros(N); tool_id = np.full(N, None, dtype=object)
    kc_mult = np.ones(N); mrr_eff = df.mrr.values.copy(); imb = np.ones(N); impact = np.zeros(N)
    chat = np.zeros(N); chat_f = np.full(N, 950.0); leak = np.zeros(N); trip = np.zeros(N, bool)
    starts = {}
    for jid, j in jdf.iterrows():
        m = job == jid
        ii = np.nonzero(m)[0]
        if not len(ii):
            continue
        starts[jid] = ii[0]
        tl = tool_by_id[j.tool_id]
        mm = df.mrr.values[ii].copy()
        mods = job_mods.get(jid, {})
        if j.special in ('breakage', 'vacuum_trip'):
            kb = mods['k_event']
            if j.special == 'breakage':
                mm[kb:] *= 0.03
                impact[ii[kb]] = 8.0
                imb[ii[kb:]] = 2.5
            else:
                trip[ii[kb:]] = True
                impact[ii[kb + 1]] = 4.0
        mrr_eff[ii] = mm
        cum = vol_tool[j.tool_id] + np.cumsum(mm) / 1000.0
        w = G.wear_curve(cum, tl['life_cm3'])
        vol_tool[j.tool_id] = cum[-1]
        wear[ii] = w; tool_id[ii] = j.tool_id
        mat = 2.1 if j.special == 'material' else 1.0
        kc_mult[ii] = j.density * mat * (1 + 0.9 * np.clip(w, 0, 1.4) ** 1.5)
        if j.prog == 'PRG-DONER' and j.day in chatter_days:
            deep = (df.zmin.values[ii] <= -11.9) & (mm > 300) & (rng.random() < 0.45)
            chat[ii[deep]] = rng.uniform(1.2, 1.8)
            chat_f[ii] = rng.uniform(880, 1020)
            if deep.any():
                jdf.loc[jid, 'quality'] = 'NOK'; jdf.loc[jid, 'defect'] = 'rough_surface_chatter_marks'
                anomalies.append(dict(type='chatter', category='process', start=int(ts[ii[deep][0]]), end=int(ts[ii[deep][-1]]) + 1, severity=0.7,
                                      signals='vib_band_750_1500_g,vib_rms_g,vib_dom_freq_hz', desc='Derin pasolarda tirlama (kararsiz kesme)', job=jid, params=dict(freq_hz=round(float(chat_f[ii][0]), 1))))
        if j.special in ('override160', 'override200'):
            anomalies.append(dict(type='overload_feed_override', category='process', start=int(j.start), end=int(j.end), severity=0.6 if j.ovr < 2 else 0.85,
                                  signals='spindle_load_pct,spindle_power_kw,vib_rms_g', desc=f'Ilerleme override %{int(j.ovr*100)} (operator hatasi), spindle asiri yuk', job=jid, params=dict(override_pct=int(j.ovr * 100))))
            jdf.loc[jid, 'quality'] = 'NOK'; jdf.loc[jid, 'defect'] = 'burn_marks_edge'
        if j.special == 'material':
            anomalies.append(dict(type='overload_wrong_material', category='process', start=int(j.start), end=int(j.end), severity=0.7,
                                  signals='spindle_load_pct,spindle_power_kw,spindle_temp_c,vib_rms_g', desc='Yanlis/yogun malzeme yuklendi (kc x2.1)', job=jid, params=dict(kc_factor=2.1)))
            jdf.loc[jid, 'quality'] = 'NOK'; jdf.loc[jid, 'defect'] = 'burn_marks_edge'
        if j.special == 'breakage':
            kb = mods['k_event']
            anomalies.append(dict(type='tool_breakage', category='failure', start=int(ts[ii[kb]]), end=int(j.end), severity=1.0,
                                  signals='spindle_load_pct,spindle_power_kw,vib_peak_g,vib_kurtosis,vib_1x_g', desc='Takim kirildi; program bos kesmeye devam etti, operator fark edip durdurdu', job=jid, params=dict(reaction_s=mods['react'])))
        if j.special == 'vacuum_trip':
            kb = mods['k_event']
            anomalies.append(dict(type='vacuum_loss_trip', category='failure', start=int(ts[ii[kb]]), end=int(j.end), severity=1.0,
                                  signals='vacuum_kpa,vib_peak_g,vib_kurtosis,machine_power_kw', desc='Vakum pompasi termik atti, parca kaydi, operator acil stop', job=jid, params={}))
        if j.special is None and jid in jdf.index and j.status == 'completed':
            wmax = w.max()
            if wmax >= 0.95:
                jdf.loc[jid, 'quality'] = 'NOK'; jdf.loc[jid, 'defect'] = 'edge_chipping'
        jdf.loc[jid, 'tool_wear_start'] = float(w[0]); jdf.loc[jid, 'tool_wear_end'] = float(w[-1])
    for tid, v in vol_tool.items():
        tool_by_id[tid]['volume_cm3'] = v
        tool_by_id[tid]['final_wear'] = float(G.wear_curve(v, tool_by_id[tid]['life_cm3']))
    # asinma anomalisi (>=0.85) bolgeleri
    worn = (wear >= 0.85) & (job >= 0)
    for tid in tool_by_id:
        ii = np.nonzero(worn & (tool_id == tid))[0]
        if len(ii):
            anomalies.append(dict(type='tool_worn', category='degradation', start=int(ts[ii[0]]), end=int(ts[ii[-1]]) + 1, severity=float(min(1, wear[ii].max())),
                                  signals='spindle_load_pct,spindle_power_kw,vib_band_750_1500_g,vib_rms_g', desc=f'Takim asinma esigini (0.85) asti: {tid}', job=None, params=dict(tool_id=tid, max_wear=round(float(wear[ii].max()), 3))))

    # ---------------------------------------------------------------- zaman pencereli bozulmalar
    spin = df.rpm.values > 100
    collet = (ts >= plan[('collet', 20)][0]) & (ts < plan[('collet', 20)][1])
    imb = np.where(collet & spin, 5.0, imb)
    anomalies.append(dict(type='loose_collet_imbalance', category='mechanical', start=plan[('collet', 20)][0], end=plan[('collet', 20)][1], severity=0.6,
                          signals='vib_1x_g,vib_rms_g,vib_band_250_750_g', desc='Gevsek pens/somun: 1x dengesizlik titresimi', job=None, params=dict(imbalance_factor=5)))
    l0, l1 = plan[('leak', 18)]
    leak_w = (ts >= l0) & (ts < l1)
    leak[leak_w] = 0.8 * lin(ts[leak_w], l0, l1)
    anomalies.append(dict(type='vacuum_leak', category='mechanical', start=l0, end=l1, severity=0.6, signals='vacuum_kpa,vib_band_250_750_g,vib_kurtosis',
                          desc='Vakum tablasi conta kacagi: basinc kademeli dusuyor, parca mikro-hareketi', job=None, params=dict(max_leak=0.8)))
    b0, b1, bfix = bear
    # rulman bozulmasi duvar saatiyle degil spindle calisma suresiyle ilerler
    run_s = np.cumsum(spin & (ts >= b0) & (ts < b1))
    tot = max(1, run_s[np.searchsorted(ts, b1) - 1])
    bearing = np.where((ts >= b0) & (ts < bfix), np.clip(run_s / tot, 0, 1) ** 2.5, 0.0)
    bearing = np.clip(bearing, 0, 1.15)
    bi = np.nonzero(bearing >= 0.35)[0]
    anomalies.append(dict(type='spindle_bearing_degradation', category='degradation', start=int(ts[bi[0]]), end=bfix, severity=1.0,
                          signals='vib_band_1500_3200_g,vib_kurtosis,vib_centroid_hz,spindle_temp_c,spindle_power_kw', desc='Spindle rulmani dis bilezik hasari (BPFO=5.6x), 24 Kasimda sessizce basliyor; etiket b>=0.35', job=None,
                          params=dict(bpfo_order=5.6, start_silent=iso_s(b0), label_threshold=0.35)))
    fan = (ts >= plan[('fan', 23)][0]) & (ts < plan[('fan', 23)][1])
    fan_end_lbl = G.local(2026, 11, 23, 17, 5)
    anomalies.append(dict(type='spindle_cooling_fan_failure', category='thermal', start=plan[('fan', 23)][0], end=fan_end_lbl, severity=0.7, signals='spindle_temp_c',
                          desc='Spindle fan arizasi: isil direnc x2.6, sicaklik normalin ustune cikiyor', job=None, params=dict(r_th_factor=2.6)))
    emi = ((ts >= plan[('emi', 26)][0]) & (ts < plan[('emi', 26)][1])).astype(float)
    anomalies.append(dict(type='sensor_emi_spikes', category='sensor_fault', start=plan[('emi', 26)][0], end=plan[('emi', 26)][1], severity=0.4, signals='vib_peak_g,vib_kurtosis',
                          desc='Titresim kablosunda EMI: tekil sivri ornekler (makine normal)', job=None, params={}))
    drop = (ts >= plan[('dropout', 17)][0]) & (ts < plan[('dropout', 17)][1])
    anomalies.append(dict(type='sensor_vibration_dropout', category='sensor_fault', start=plan[('dropout', 17)][0], end=plan[('dropout', 17)][1], severity=0.3, signals='vib_*',
                          desc='Ivmeolcer SPI hatasi: titresim ozellikleri NULL, sensor_status=VIB_DROPOUT', job=None, params={}))
    stuck = (ts >= plan[('tempstuck', 20)][0]) & (ts < plan[('tempstuck', 20)][1])
    anomalies.append(dict(type='sensor_temperature_stuck', category='sensor_fault', start=plan[('tempstuck', 20)][0], end=plan[('tempstuck', 20)][1], severity=0.3, signals='spindle_temp_c',
                          desc='Sicaklik sensoru donuk deger (status OK gorunur)', job=None, params={}))
    gap = (ts >= plan[('gap', 23)][0]) & (ts < plan[('gap', 23)][1])
    anomalies.append(dict(type='edge_node_offline', category='data_quality', start=plan[('gap', 23)][0], end=plan[('gap', 23)][1], severity=0.3, signals='sensor_telemetry (satir yok)',
                          desc='Pi sensor dugumu yeniden basladi: satir yok, seq sifirlandi, boot_id degisti', job=None, params={}))

    # ---------------------------------------------------------------- fiziksel sinyaller
    rpm = df.rpm.values
    rr = rpm / 18000.0
    vc = np.pi * np.array([8.0 if p != 'PRG-DONER' else 6.0 for p in df.prog.values]) / 1000 * rpm / 60
    p_cut = G.KC * kc_mult * mrr_eff / 1000.0 * (1 + 0.12 * (chat > 0))           # kW
    p_idle = spin * (0.10 + 0.08 * rr + 0.22 * rr ** 2) + 0.12 * bearing * rr + 0.03 * (imb - 1) / 4 * spin
    p_mech = p_idle + p_cut
    noise = rng.normal(0, 1, (6, N))
    load_pct = np.clip(p_mech / G.P_RATED * 100 + 0.3 * noise[0] * spin, 0, None)
    p_elec = p_mech / G.ETA
    vout = 380 * np.clip(rr, 0.05, 1)
    i_act = p_elec * 1000 / (SQ3 * vout * 0.95)
    current = np.sqrt((G.I_MAG * spin) ** 2 + i_act ** 2) + 0.04 * noise[1] * spin
    force = np.where(vc > 0.5, p_cut * 1000 / np.maximum(vc, 0.5), 0)
    slip = 0.004 + 0.012 * np.clip(p_mech / G.P_RATED, 0, 1.5)
    rpm_meas = np.where(spin, rpm * (1 - slip) + 4 * noise[2], 0)
    # vakum
    pump = df.pump.values.astype(bool)
    vac_part = {'PRG-KAPAK': -76, 'PRG-KAPAK2': -76, 'PRG-RAF': -77, 'PRG-CEKMECE': -73, 'PRG-YANPANEL': -80, 'PRG-DONER': -81}
    vtarget = np.array([vac_part.get(p, 0) for p in df.prog.values], float) * pump * (1 - 0.55 * leak)
    vtarget = np.where(trip, -8.0, vtarget)
    # ortam sicakligi
    hour = ((ts + 3 * 3600) % 86400) / 3600.0
    dayk = ((ts + 3 * 3600) // 86400)
    day_base = {d: rng.uniform(12.5, 15.5) for d in np.unique(dayk)}
    amb = np.array([day_base[d] for d in dayk]) + 5.0 * np.sin(np.pi * np.clip((hour - 7.5) / 11, 0, 1)) + 0.08 * noise[3]
    # sicaklik (sirali)
    print('4) isil model / vakum / enerji', flush=True)
    p_loss = (0.6 * p_idle + 0.10 * p_cut + 0.15 * bearing * rr) * 1000
    T = np.empty(N); vac = np.empty(N)
    Tc = amb[0] + 1.0; vc_ = 0.0
    for k in range(N):
        if k and ts[k] - ts[k - 1] > 1:  # gece / bosluk: sogu
            gapd = ts[k] - ts[k - 1]
            Tc = amb[k] + (Tc - amb[k]) * math.exp(-gapd / (G.R_TH_OFF * G.C_TH))
            vc_ = 0.0
        rth = (G.R_TH * (2.6 if fan[k] else 1.0)) if spin[k] else G.R_TH_OFF
        Tc += (p_loss[k] - (Tc - amb[k]) / rth) / G.C_TH
        T[k] = Tc
        vc_ += (vtarget[k] - vc_) * (1 - math.exp(-1 / 2.5))
        vac[k] = vc_
    spindle_temp = T + 0.05 * noise[4]
    vac = vac + 0.25 * noise[5] * (np.abs(vac) > 1)
    vel = np.where(df.vcv.values >= 0, df.vcv.values, 0)
    mpow = p_elec + 0.15 + 0.25 + 0.00004 * vel + 4.0 * pump * (~trip) + 2.2 * spin + 0.02 * noise[0]
    dt_row = np.diff(ts, prepend=ts[0] - 1).clip(1, 5)
    energy = 18452.0 + np.cumsum(mpow * dt_row / 3600.0)

    # ---------------------------------------------------------------- titresim (dalga formu -> ozellik)
    print('5) titresim sentezi', flush=True)
    emit = df.emit.values.astype(bool)
    keep_idle = (df.state.values != 'IDLE') | spin | (np.abs(vac) > 2) | (ts % 5 == 0)
    out_rows = emit & keep_idle
    sens_rows = out_rows & ~gap
    is_cut = mrr_eff > 100
    leak_vib = np.where(is_cut | trip, np.where(trip, 1.0, leak), 0.0)
    feats = {k: np.full(N, np.nan) for k in ['vib_rms_g', 'vib_peak_g', 'vib_crest', 'vib_kurtosis', 'vib_band_10_250_g', 'vib_band_250_750_g',
                                            'vib_band_750_1500_g', 'vib_band_1500_3200_g', 'vib_centroid_hz', 'vib_dom_freq_hz', 'vib_1x_g']}
    # snippet secimi
    job_sec = np.zeros(N, int)
    for jid, i0 in starts.items():
        m = job == jid
        job_sec[m] = np.arange(m.sum())
    anom_mask = np.zeros(N, bool)
    for a in anomalies:
        anom_mask |= (ts >= a['start']) & (ts < a['end'])
    snip_sel = sens_rows & ~drop & ((is_cut & (job_sec % 120 == 30)) | (anom_mask & (ts % 40 == 0) & (spin | trip)) | (impact > 0) |
                                    ((job >= 0) & (ts % 900 == 0) & ~is_cut))
    calc = np.nonzero(sens_rows & ~drop)[0]
    snippets = []
    Bn = 4000
    for b in range(0, len(calc), Bn):
        ii = calc[b:b + Bn]
        p = dict(rpm=rpm_meas[ii].clip(0), force=force[ii], wear=np.where(job[ii] >= 0, wear[ii], 0) * (mrr_eff[ii] > 50), imb=imb[ii],
                 chatter=chat[ii], chatter_f=chat_f[ii], bearing=bearing[ii] * spin[ii], speed=vel[ii] / 60.0, pump=(pump[ii] & ~trip[ii]).astype(float),
                 leak_vib=leak_vib[ii], impact=impact[ii], emi=emi[ii])
        x = V.synth(rng, p)
        q = V.quantize(x)
        f = V.features(q, rpm_meas[ii].clip(0))
        for k, v in f.items():
            feats[k][ii] = v
        sel = np.nonzero(snip_sel[ii])[0]
        for s_ in sel:
            snippets.append((ii[s_], q[s_].tobytes()))
        if b // Bn % 10 == 0:
            print(f'   {b}/{len(calc)}', flush=True)

    # sensor durum
    status = np.full(N, 'OK', dtype=object)
    status[drop] = 'VIB_DROPOUT'
    st_val = spindle_temp.copy()
    si = np.nonzero(stuck)[0]
    if len(si):
        st_val[si] = round(spindle_temp[si[0]], 2)

    # ---------------------------------------------------------------- etiketler
    print('6) etiketler', flush=True)
    an_type = np.full(N, None, dtype=object); an_cat = np.full(N, None, dtype=object); an_ev = np.full(N, -1); an_sev = np.zeros(N)
    prio = {'failure': 5, 'process': 4, 'mechanical': 3, 'thermal': 3, 'degradation': 2, 'sensor_fault': 1, 'data_quality': 0}
    anomalies.sort(key=lambda a: a['start'])
    for eid, a in enumerate(anomalies):
        a['event_id'] = eid + 1
    for a in sorted(anomalies, key=lambda a: prio[a['category']]):
        m = (ts >= a['start']) & (ts < a['end'])
        if a['type'] == 'tool_worn':
            m &= (tool_id == a['params']['tool_id']) & (wear >= 0.85) & (job >= 0)
        if a['type'] == 'spindle_bearing_degradation':
            m &= (bearing >= 0.35) & spin
        if a['type'] in ('loose_collet_imbalance', 'spindle_cooling_fan_failure'):
            m &= spin
        if a['type'] == 'vacuum_leak':
            m &= pump
        an_type[m] = a['type']; an_cat[m] = a['category']; an_ev[m] = a['event_id']
        an_sev[m] = np.maximum(an_sev[m], a['severity'] if a['type'] not in ('tool_worn', 'spindle_bearing_degradation') else np.clip(np.where(a['type'] == 'tool_worn', wear[m], bearing[m]), 0, 1))
    is_anom = np.array([t is not None and c not in ('data_quality',) for t, c in zip(an_type, an_cat)])
    dayv = pd.to_datetime(ts + 3 * 3600, unit='s').day
    split = np.where(np.isin(dayv, [16, 17, 18, 19]), 'train', np.where(np.isin(dayv, [20, 23]), 'validation', 'test'))

    # ---------------------------------------------------------------- yaz
    print('7) SQLite', flush=True)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    if os.path.exists(OUT):
        os.remove(OUT)
    con = sqlite3.connect(OUT)
    con.executescript(open(os.path.join(os.path.dirname(__file__), 'schema.sql')).read())
    ts_ms = ts * 1000
    iso_all = np.array([iso_s(x) for x in ts])
    jcode = {jid: f"J-{datetime.fromtimestamp(int(j.start) + 3*3600, tz=timezone.utc).strftime('%Y%m%d')}-{jid:04d}" for jid, j in jdf.iterrows()}
    jcode_arr = np.array([jcode.get(j) if j >= 0 else None for j in job], dtype=object)
    prog_arr = np.where(df.prog.values == '', None, df.prog.values)

    # dugumler
    nodes = [('mach3-pc-01', 'cnc_controller_collector', 'Windows 10 PC: Mach3 R3.043.062 + PowerShell toplayici v1.2 (salt okuma)', 'DESKTOP-XXXXXXX (anonim)', '10.10.20.11', 'atolye/cnc01/controller', 'real+synthetic'),
             ('pi5-edge-01', 'edge_sensor_ml', 'Raspberry Pi 5 8GB: IIS3DWB titresim (SPI), Modbus enerji analizoru + VFD guc, PT100 (MAX31865), vakum transduseri 4-20 mA, ortam sicakligi', 'pi5-edge-01', '10.10.20.21', 'atolye/cnc01/sensors', 'synthetic'),
             ('mqtt-broker-01', 'message_broker', 'Mosquitto, TLS 8883 (ornek)', 'srv-ot-01', '10.10.30.5', None, 'documentation_only'),
             ('cam-01', 'vision_camera', 'Goruntu isleme ekibi icin ayrilmis dugum (bu veri setinde goruntu yok)', 'cam-01', '10.10.20.31', 'atolye/cnc01/vision', 'placeholder')]
    con.executemany('INSERT INTO nodes VALUES (?,?,?,?,?,?,?)', nodes)

    # programlar
    for pid, p in P.items():
        con.execute('INSERT INTO programs VALUES (?,?,?,?,?,?,?,?,?,?,?)', (pid, p['name'], p['file_name'], p['source'], p['tool_d'], p['material'], p['thickness'],
                     p['signature'], p['duration_s'], round(p['volume_cm3'], 1), p['text']))
    # takimlar
    for tt in tools:
        con.execute('INSERT INTO tools VALUES (?,?,?,?,?,?,?,?,?,?)', (tt['tool_id'], tt['description'], tt['diameter_mm'], iso_s(tt['installed_ts']),
                    iso_s(tt['removed_ts']) if tt['removed_ts'] else None, round(tt['volume_cm3'], 1), round(tt['life_cm3'], 0), round(tt.get('final_wear', 0), 3), tt['removal_reason'],
                    'synthetic'))
    # isler
    for jid, j in jdf.iterrows():
        rs = j.get('real') if isinstance(j.get('real'), dict) else None
        con.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', (jcode[jid], f"P-{jcode[jid][2:]}", j.prog, iso_s(j.start), int(j.start) * 1000, iso_s(j.end), int(j.end) * 1000,
                    int(j.end - j.start), j.status, j.tool_id, round(float(j.get('tool_wear_start', np.nan)), 3) if not pd.isna(j.get('tool_wear_start', np.nan)) else None,
                    round(float(j.get('tool_wear_end', np.nan)), 3) if not pd.isna(j.get('tool_wear_end', np.nan)) else None,
                    int(j.ovr * 100), round(float(j.density), 3), j.quality, j.defect,
                    'real' if rs else 'synthetic', json.dumps(dict(file=rs['file'], fit_err_mm=round(rs['fit_err_mm'], 2), sim_offset_s=round(rs['offset_s'], 1))) if rs else None))
    # olaylar
    con.executemany('INSERT INTO machine_events (ts_utc, ts_ms, node_id, event_type, job_id, details) VALUES (?,?,?,?,?,?)',
                    [(iso_s(e['ts']), int(e['ts']) * 1000, 'mach3-pc-01' if not e['event_type'].startswith('VACUUM') else 'pi5-edge-01', e['event_type'], jcode.get(e['job']) if e['job'] is not None else None, json.dumps(e['details'], ensure_ascii=False))
                     for e in sorted(events, key=lambda e: e['ts'])])
    con.executemany('INSERT INTO maintenance_log (ts_utc, ts_ms, action, performed_by, note) VALUES (?,?,?,?,?)',
                    [(iso_s(m['ts']), int(m['ts']) * 1000, m['action'], m['by'], m['note']) for m in sorted(maint, key=lambda m: m['ts'])])
    con.executemany('INSERT INTO anomaly_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                    [(a['event_id'], a['type'], a['category'], iso_s(a['start']), int(a['start']) * 1000, iso_s(a['end']), int(a['end']) * 1000, round(float(a['severity']), 3),
                      a['signals'], a['desc'], jcode.get(a['job']) if a['job'] is not None else None, json.dumps(a['params'], ensure_ascii=False)) for a in anomalies])

    # kontrolcu telemetrisi
    o = np.nonzero(out_rows)[0]
    mx = df.x.values + G.G54[0]; my = df.y.values + G.G54[1]; mz = df.z.values + G.G54[2]
    real_mask = df.src.values != 'synthetic_sim'
    vbs = df.src.values == 'real_mach3_vbs_logger'
    def nn(a, mask):
        a = a.astype(object); a[mask] = None; return a
    line_v = nn(df.line.values.astype(float), df.line.values < 0)
    vxv, vyv, vzv, vcvv = [nn(df[c].values.astype(float), df[c].values < 0) for c in ('vx', 'vy', 'vz', 'vcv')]
    mxv, myv, mzv = nn(mx, vbs | (df.state.values == 'X')), nn(my, vbs), nn(mz, vbs)
    for s in real:
        if s['kind'] == 'collector':
            m = np.isin(ts, s['rows']['ts']) & (df.src.values == 'real_mach3_collector')
            k = np.searchsorted(s['rows']['ts'], ts[m])
            mxv[m], myv[m], mzv[m] = s['mach'][0][k], s['mach'][1][k], s['mach'][2][k]
    seq_c = np.cumsum(out_rows)
    ctrl = list(zip(iso_all[o], ts_ms[o], ['mach3-pc-01'] * len(o), seq_c[o], df.src.values[o], jcode_arr[o], prog_arr[o], df.state.values[o], line_v[o],
                    np.round(df.x.values[o], 3), np.round(df.y.values[o], 3), np.round(df.z.values[o], 3), mxv[o], myv[o], mzv[o], vxv[o], vyv[o], vzv[o], vcvv[o],
                    df.feed.values[o], df.ovr.values[o], df.S.values[o].astype(int), df.moving.values[o].astype(int), (df.state.values[o] == 'ESTOP').astype(int)))
    con.executemany('INSERT INTO controller_telemetry VALUES (' + ','.join('?' * 24) + ')', [tuple(None if (isinstance(v, float) and np.isnan(v)) else (v.item() if hasattr(v, 'item') else v) for v in r) for r in ctrl])
    # sensor telemetrisi
    so = np.nonzero(sens_rows)[0]
    seq_s = np.zeros(N, int); boot = np.full(N, 'b-0001', dtype=object)
    cnt = 0; bid = 1
    for k in range(N):
        if gap[k] and (k == 0 or not gap[k - 1]):
            bid += 1; cnt = 0
        if sens_rows[k]:
            cnt += 1; seq_s[k] = cnt; boot[k] = f'b-{bid:04d}'
    def r3(a, d=3): return np.round(a, d)
    sens = {
        'ts_utc': iso_all[so], 'ts_ms': ts_ms[so], 'node_id': ['pi5-edge-01'] * len(so), 'seq': seq_s[so], 'boot_id': boot[so], 'source': ['synthetic'] * len(so),
        'spindle_rpm': r3(rpm_meas[so], 1), 'spindle_power_kw': r3(p_elec[so] + 0.01 * noise[2][so] * spin[so]), 'spindle_load_pct': r3(load_pct[so], 2),
        'spindle_current_a': r3(current[so]), 'spindle_temp_c': r3(st_val[so], 2), 'ambient_temp_c': r3(amb[so], 2), 'vacuum_kpa': r3(vac[so], 2),
        'machine_power_kw': r3(mpow[so]), 'energy_kwh': r3(energy[so], 4)}
    for k, v in feats.items():
        sens[k] = r3(v[so], 4)
    sens['sensor_status'] = status[so]
    sdf = pd.DataFrame(sens)
    sdf.to_sql('sensor_telemetry', con, if_exists='append', index=False)
    # etiketler
    lo = o
    ldf = pd.DataFrame({'ts_utc': iso_all[lo], 'ts_ms': ts_ms[lo], 'job_id': jcode_arr[lo], 'program_id': prog_arr[lo], 'machine_state': df.state.values[lo],
                        'is_cutting': is_cut[lo].astype(int), 'mrr_mm3_s': r3(mrr_eff[lo], 1), 'tool_id': tool_id[lo], 'tool_wear': r3(np.where(job[lo] >= 0, wear[lo], np.nan), 4),
                        'bearing_degradation': r3(bearing[lo], 4), 'is_anomaly': is_anom[lo].astype(int), 'anomaly_type': an_type[lo], 'anomaly_category': an_cat[lo],
                        'anomaly_event_id': np.where(an_ev[lo] > 0, an_ev[lo], None), 'severity': r3(an_sev[lo], 3),
                        'sensor_row_present': sens_rows[lo].astype(int), 'data_source': df.src.values[lo], 'split': split[lo]})
    ldf.to_sql('labels', con, if_exists='append', index=False)
    # titresim parcalari
    srows = []
    for k, blob in snippets:
        srows.append((iso_all[k], int(ts_ms[k]), 'pi5-edge-01', V.FS, V.N, V.LSB, 'radial_x', jcode_arr[k], int(is_cut[k]), int(is_anom[k]), an_type[k], blob))
    con.executemany('INSERT INTO vibration_snippets (ts_utc, ts_ms, node_id, fs_hz, n_samples, g_per_lsb, axis, job_id, is_cutting, is_anomaly, anomaly_type, samples_int16_le) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', srows)
    # gercek ham kayitlar
    print('8) gercek ham kayitlar + Bosch', flush=True)
    col, vb = R.raw_tables()
    col['ts_ms'] = pd.to_datetime(col.read_utc).astype('int64') // 10**6
    col['ts_utc'] = pd.to_datetime(col.read_utc).dt.strftime('%Y-%m-%dT%H:%M:%S.%f').str[:-3] + 'Z'
    col['value'] = col['value'].str.replace(GIZLI_KULLANICI, '<user>', regex=False).str.replace(GIZLI_BILGISAYAR, 'DESKTOP-XXXXXXX', regex=False)
    col[['ts_utc', 'ts_ms', 'source_file', 'collector_version', 'job_id', 'sample_id', 'record_type', 'address', 'field_name', 'value', 'quality']].rename(
        columns={'job_id': 'collector_job_id'}).to_sql('mach3_real_raw', con, if_exists='append', index=False)
    vb['ts_ms'] = pd.to_datetime(vb.ts_utc).astype('int64') // 10**6
    vb['file'] = vb['file'].str.replace(GIZLI_KULLANICI, '<user>', regex=False)
    vb[['ts_utc', 'ts_ms', 'source_file', 'local_time', 'file', 'X', 'Y', 'Z', 'feed', 'S', 'moving']].rename(
        columns={'file': 'loaded_program', 'X': 'work_x', 'Y': 'work_y', 'Z': 'work_z', 'feed': 'feed_dro818', 'S': 'spindle_s_dro817'}).to_sql('mach3_real_vbs_log', con, if_exists='append', index=False)
    # Bosch dis dogrulama seti
    brows = []
    for f in sorted(glob.glob(BOSCH + '/data/*/*/*/*.h5')):
        parts = f.split('/')
        mach, op, lab = parts[-4], parts[-3], parts[-2]
        import h5py
        a = h5py.File(f)['vibration_data'][:]
        a16 = np.clip(a, -32768, 32767).astype('<i2')
        tf = '_'.join(os.path.basename(f).split('_')[1:3])
        brows.append((f'{mach}/{op}/{lab}/' + os.path.basename(f), mach, op, tf, lab, 1 if lab == 'bad' else 0, 2000, a.shape[0], 'xyz_interleaved_int16_le_zlib', zlib.compress(a16.tobytes(), 6)))
    ext = OUT.replace('.sqlite', '_ext_bosch.sqlite')
    if os.path.exists(ext):
        os.remove(ext)
    ce = sqlite3.connect(ext)
    ce.execute('CREATE TABLE ext_bosch_cnc_vibration (file_name TEXT PRIMARY KEY, machine TEXT, process TEXT, timeframe TEXT, label TEXT, is_anomaly INTEGER, fs_hz INTEGER, n_samples INTEGER, encoding TEXT, data BLOB)')
    ce.executemany('INSERT INTO ext_bosch_cnc_vibration VALUES (?,?,?,?,?,?,?,?,?,?)', brows)
    ce.execute("CREATE TABLE source (key TEXT, value TEXT)")
    ce.executemany('INSERT INTO source VALUES (?,?)', [('dataset', 'Bosch CNC Machining Dataset (alt kume: 70 anormal + 90 normal surec)'), ('citation', 'Tnani M.-A., Feil M., Diepold K. Smart Data Collection System for Brownfield CNC Milling Machines: A New Benchmark Dataset for Data-Driven Machine Monitoring. Procedia CIRP 107 (2022) 131-136. doi:10.1016/j.procir.2022.04.022'),
                                                    ('url', 'https://github.com/boschresearch/CNC_Machining'), ('license', 'CC BY 4.0 (veri)'), ('encoding', 'data = zlib.compress(int16 little-endian, ornek sirasi x0,y0,z0,x1,y1,z1,...); fs = 2000 Hz; birim sensor ham sayimi'),
                                                    ('decode_python', "np.frombuffer(zlib.decompress(blob), dtype='<i2').reshape(-1, 3)")])
    ce.commit(); ce.close()
    con.commit()
    # dokumantasyon
    con.executescript(open(os.path.join(os.path.dirname(__file__), 'docs.sql')).read())
    meta = dict(generated_utc=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), seed=G.SEED, rows_controller=int(len(o)), rows_sensor=int(len(so)),
                rows_labels=int(len(lo)), jobs=int(len(jdf)), anomaly_events=len(anomalies), snippets=len(srows), bosch_files=len(brows),
                sim_validation=[dict(file=s['file'], fit_err_mm=round(s['fit_err_mm'], 2), offset_s=round(s['offset_s'], 1)) for s in real])
    con.execute("INSERT INTO dataset_info VALUES ('build_summary', ?)", (json.dumps(meta, ensure_ascii=False),))
    for fn in ('gcode_sim.py', 'programs.py', 'vibration.py', 'gen_dataset.py', 'real_data.py', 'assemble.py', 'schema.sql'):
        con.execute('INSERT INTO doc_generator_code VALUES (?,?)', (fn, open(os.path.join(os.path.dirname(__file__), fn)).read()))
    con.commit()
    con.execute('VACUUM')
    con.close()
    print(json.dumps(meta, indent=1, ensure_ascii=False))


if __name__ == '__main__':
    main()
