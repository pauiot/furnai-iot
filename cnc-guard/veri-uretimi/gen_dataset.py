"""CNC dijital ikiz / TinyML anomali veri seti ureticisi.

Iskelet gercek: Mach3 kayitlari + kullanicinin G-code dosyalari (zamanlama simulatoru gercekle dogrulandi).
Sensorler (spindle guc/yuk/akim, titresim, sicaklik, vakum, enerji) fiziksel modelle sentetik.
Butun zaman damgalari UTC.
"""
import json, math, sqlite3, zlib, hashlib, os, re, sys
from datetime import datetime, timedelta, timezone
import numpy as np
import pandas as pd

from gcode_sim import simulate, bbox_material, DT
from programs import GENERATED
import vibration as V

SEED = 20261128
rng = np.random.default_rng(SEED)
TZ = timezone(timedelta(hours=3))
UPL = os.environ.get("MACH3_LOG_DIR", "ham_kayitlar").rstrip("/") + "/"   # Mach3 ham kayit klasoru
OUT = sys.argv[1] if len(sys.argv) > 1 else "cnc_digital_twin.sqlite"

# ------------------------------------------------------------------ fiziksel sabitler
P_RATED = 6.0        # kW, spindle anma mekanik gucu (varsayim; VFD etiketi 7.5 kW/380 V)
I_RATED = 12.5       # A
I_MAG = 3.0          # A, miknatislanma akimi
ETA = 0.85
KC = 0.55            # J/mm^3, MDF-Lam ozgul kesme enerjisi (varsayim)
R_TH = 0.058         # K/W spindle calisirken (fan acik)
R_TH_OFF = 0.11      # K/W spindle duruyorken
C_TH = 26000.0       # J/K
VAC_NOMINAL = -78.0  # kPa
G54 = np.array([3005.15856542, -1275.96872785, -201.46834035])  # gercek kayitlardan (VAR 5221-5223)


def local(y, mo, d, h, mi=0, s=0):
    return int(datetime(y, mo, d, h, mi, s, tzinfo=TZ).timestamp())


def iso(ts_ms):
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


# ------------------------------------------------------------------ programlar
def load_programs():
    P = {}
    real = [('PRG-KAPAK', 'Kapak', 'Kapak.txt', 'real_user_file', 8.0, 'Yildiz Entegre MDF-Lam 18 mm VT 068 Beyaz', 18.0),
            ('PRG-KAPAK2', 'Kapak (2)1', 'Kapak_2_1.txt', 'real_user_file', 8.0, 'Yildiz Entegre MDF-Lam 18 mm VT 068 Beyaz', 18.0),
            ('PRG-DONER', 'döner', 'doner.txt', 'real_user_file', 6.0, 'MDF 30 mm (Vectric, 1210x2800)', 30.0)]
    for pid, name, fn, src, td, mat, th in real:
        P[pid] = dict(name=name, file_name=fn.replace('Kapak_2_1', 'Kapak (2)1').replace('doner', 'döner'),
                      text=open(fn, encoding='latin-1').read(), source=src, tool_d=td, material=mat, thickness=th)
    for pid, (name, f) in zip(['PRG-RAF', 'PRG-CEKMECE', 'PRG-YANPANEL'], GENERATED.items()):
        P[pid] = dict(name=name, file_name=name + '.txt', text=f(), source='generated_furnai_style', tool_d=8.0,
                      material='Yildiz Entegre MDF-Lam 18 mm VT 068 Beyaz', thickness=18.0)
    for pid, p in P.items():
        d0 = simulate(p['text'], [1.0])
        mat = bbox_material(d0, p['tool_d'] / 2 + 2)
        d = simulate(p['text'], [1.0], material=mat, tool_d=p['tool_d'], grid=0.5)
        p['sim'] = d
        p['mat'] = mat
        p['sec'] = per_second(d)
        p['signature'] = hashlib.sha1(p['text'].encode('latin-1', 'replace')).hexdigest()[:16]
        p['duration_s'] = len(p['sec']['x'])
        p['volume_cm3'] = float(d['mrr'].sum() * DT / 1000)
        print(f"  {pid}: {p['duration_s']} s, {p['volume_cm3']:.0f} cm3", flush=True)
    return P


def per_second(d):
    n = int(math.ceil(len(d['t']) / 100))
    pad = n * 100 - len(d['t'])
    def padv(a): return np.concatenate([a, np.repeat(a[-1:], pad)]) if pad else a
    end = np.arange(n) * 100 + 99
    s = {}
    for k in ('x', 'y', 'z', 'vx', 'vy', 'vz', 'vcv', 'line', 'feed', 'S', 'moving', 'spindle'):
        s[k] = padv(d[k])[end]
    st = padv(d['state'])
    s['state'] = np.where(st[end] == 'PAUSE', 'PAUSE', 'RUN')
    s['rpm'] = padv(d['rpm']).reshape(n, 100).mean(1)
    s['mrr'] = padv(d['mrr']).reshape(n, 100).mean(1)
    s['zmin'] = padv(d['z']).reshape(n, 100).min(1)
    return s


# ------------------------------------------------------------------ zaman cizelgesi
COLS = ['ts', 'state', 'job', 'prog', 'line', 'x', 'y', 'z', 'vx', 'vy', 'vz', 'vcv', 'feed', 'ovr', 'S', 'moving',
        'rpm', 'mrr', 'zmin', 'pump', 'emit', 'src', 'mach_ok']


class Timeline:
    def __init__(self):
        self.parts = []

    def add(self, ts0, n, **kw):
        if n <= 0:
            return
        seg = {'ts': ts0 + np.arange(n)}
        for c in COLS[1:]:
            v = kw.get(c, DEFAULTS[c])
            seg[c] = np.asarray(v) if np.ndim(v) else np.full(n, v)
        self.parts.append(seg)

    def frame(self):
        out = {c: np.concatenate([p[c] for p in self.parts]) for c in COLS}
        return pd.DataFrame(out)


DEFAULTS = dict(state='IDLE', job=-1, prog='', line=0, x=0.0, y=0.0, z=20.32, vx=0.0, vy=0.0, vz=0.0, vcv=0.0, feed=1500.0,
                ovr=100, S=0, moving=0, rpm=0.0, mrr=0.0, zmin=20.32, pump=0, emit=1, src='synthetic_sim', mach_ok=1)


def job_rows(p, pause_s, ovr=1.0, hold=None):
    """Programin saniyelik dizisini isin parametrelerine gore uret."""
    s = p['sec']
    n = len(s['x'])
    pidx = np.nonzero(s['state'] == 'PAUSE')[0]
    idx = np.arange(n)
    if len(pidx):
        ps = pidx[0]
        pe = pidx[-1]
        idx = np.concatenate([np.arange(ps), np.full(max(1, pause_s), ps), np.arange(pe + 1, n)])
        after = ps + max(1, pause_s)
    else:
        after = 0
    scale = np.ones(len(idx))
    if ovr != 1.0:  # ilerleme override: pause sonrasi zaman sikistirma
        tail = idx[after:]
        k = np.arange(int(math.ceil(len(tail) / ovr)))
        tail2 = tail[np.clip(np.round(k * ovr).astype(int), 0, len(tail) - 1)]
        idx = np.concatenate([idx[:after], tail2])
        scale = np.concatenate([np.ones(after), np.full(len(tail2), ovr)])
    r = {k: s[k][idx].copy() for k in ('x', 'y', 'z', 'vx', 'vy', 'vz', 'vcv', 'line', 'feed', 'S', 'moving', 'rpm', 'mrr', 'zmin', 'state')}
    for k in ('vx', 'vy', 'vz', 'vcv', 'mrr'):
        r[k] = r[k] * scale
    if hold is not None:  # operatorun normal Feed Hold'u: (saniye, sure)
        h0, hd = hold
        h0 = min(h0, len(idx) - 1)
        keep = {k: v[h0] for k, v in r.items()}
        for k in r:
            ins = np.full(hd, keep[k], dtype=r[k].dtype)
            if k in ('vx', 'vy', 'vz', 'vcv', 'mrr', 'moving'):
                ins = np.zeros(hd, dtype=r[k].dtype)
            if k == 'state':
                ins = np.full(hd, 'HOLD')
            r[k] = np.concatenate([r[k][:h0], ins, r[k][h0:]])
    r['ovr'] = np.full(len(r['x']), int(round(ovr * 100)))
    return r


def wear_curve(V_cm3, life):
    u = V_cm3 / life
    return 0.15 * (1 - np.exp(-u / 0.05)) + 0.55 * u + 0.30 * u ** 4


# ------------------------------------------------------------------ olay plani (yerel saat)
DAYS = [(2026, 11, d) for d in (16, 17, 18, 19, 20, 23, 24, 25, 26, 27)]


def build(P):
    TL = Timeline()
    jobs, tools, events, maint, anomalies = [], [], [], [], []
    job_mods = {}   # job index -> dict of modifiers
    tool_state = {'D8': None, 'D6': None}
    tool_seq = {'D8': 0, 'D6': 0}
    late_tool = {2}  # 2. D8 takim gec degistirilecek

    def new_tool(kind, ts, reason):
        tool_seq[kind] += 1
        tid = f"T-{kind}-{tool_seq[kind]:03d}"
        life = rng.uniform(38000, 52000) if kind == 'D8' else rng.uniform(30000, 40000)
        thr = 1.04 if (kind == 'D8' and tool_seq[kind] in late_tool) else rng.uniform(0.84, 0.97)
        t = dict(tool_id=tid, kind=kind, diameter_mm=8.0 if kind == 'D8' else 6.0, life_cm3=life, thr=thr,
                 installed_ts=ts, removed_ts=None, volume_cm3=0.0, removal_reason=None,
                 description='Duz freze D8 Kontur 2 agiz karbur' if kind == 'D8' else 'End Mill D6 2 agiz karbur')
        tools.append(t)
        tool_state[kind] = t
        return t

    def remove_tool(kind, ts, reason):
        t = tool_state[kind]
        if t:
            t['removed_ts'] = ts; t['removal_reason'] = reason

    weights = {'PRG-KAPAK': .30, 'PRG-KAPAK2': .15, 'PRG-RAF': .15, 'PRG-CEKMECE': .15, 'PRG-YANPANEL': .15, 'PRG-DONER': .10}
    new_tool('D8', local(2026, 11, 16, 7, 50), 'initial')
    new_tool('D6', local(2026, 11, 16, 7, 50), 'initial')

    def ev(ts, etype, job=None, **det):
        events.append(dict(ts=ts, event_type=etype, job=job, details=det))

    def anomaly(atype, cat, t0, t1, sev, signals, desc, job=None, **params):
        anomalies.append(dict(type=atype, category=cat, start=t0, end=t1, severity=sev, signals=signals, desc=desc, job=job, params=params))

    # planlanmis olaylar (yerel)
    plan = {
        ('dropout', 17): (local(2026, 11, 17, 11, 5), local(2026, 11, 17, 11, 9)),
        ('leak', 18): (local(2026, 11, 18, 13, 30), local(2026, 11, 18, 15, 0)),
        ('collet', 20): (local(2026, 11, 20, 10, 20), local(2026, 11, 20, 11, 50)),
        ('tempstuck', 20): (local(2026, 11, 20, 14, 0), local(2026, 11, 20, 14, 35)),
        ('gap', 23): (local(2026, 11, 23, 10, 40), local(2026, 11, 23, 10, 46)),
        ('fan', 23): (local(2026, 11, 23, 14, 30), local(2026, 11, 24, 7, 40)),
        ('emi', 26): (local(2026, 11, 26, 9, 30), local(2026, 11, 26, 9, 40)),
    }
    special_jobs = {  # (gun, yaklasik saat) -> tur
        (17, 14, 10): 'override160', (18, 10, 45): 'breakage', (23, 15, 20): 'material', (24, 10, 0): 'override200',
        (24, 14, 20): 'breakage', (25, 11, 15): 'vacuum_trip'}
    chatter_days = {19, 26}
    bearing_t0, bearing_t1 = local(2026, 11, 24, 8, 0), local(2026, 11, 26, 14, 0)
    bearing_fix = local(2026, 11, 26, 15, 30)
    maint.append(dict(ts=bearing_fix, action='spindle_bearing_replaced', by='bakim', note='Yuksek titresim alarmi sonrasi spindle rulmanlari degistirildi (14:10-15:40 durus)'))
    anomalies_fixed = []

    job_i = 0
    used_special = set()
    pending = []  # siradaki isler (programlar)
    current_tool = 'D8'
    for (y, mo, dd) in DAYS:
        t = local(y, mo, dd, 7, 52)
        day_end = local(y, mo, dd, 17, 0) if dd != 27 else local(y, mo, dd, 15, 0)
        breaks = [(local(y, mo, dd, 10, 0), local(y, mo, dd, 10, 15)), (local(y, mo, dd, 12, 0), local(y, mo, dd, 12, 45)),
                  (local(y, mo, dd, 15, 0), local(y, mo, dd, 15, 10))]
        if dd == 26:
            breaks.append((local(y, mo, dd, 14, 10), local(y, mo, dd, 15, 40)))  # rulman degisimi durusu
        ev(t, 'MACHINE_POWER_ON')
        # sabah: bakim / takim kontrolu
        if dd == 24:
            maint.append(dict(ts=local(y, mo, dd, 7, 40), action='spindle_fan_replaced', by='bakim', note='Spindle sogutma fani arizasi giderildi'))
        TL.add(t, local(y, mo, dd, 8, 0) - t)
        t = local(y, mo, dd, 8, 0)
        # isinma: 5 dk S12000, hareketsiz (rulman isinmasi icin normal pratik)
        wu = 300
        rp = np.minimum(12000, np.arange(wu) * 8000.0)
        TL.add(t, wu, S=12000, rpm=rp, state='IDLE')
        ev(t, 'SPINDLE_WARMUP', rpm=12000, duration_s=wu)
        t += wu
        TL.add(t, 20, rpm=np.maximum(0, 12000 - np.arange(20) * 8000.0))
        t += 20
        batch_left = 0
        prog = None
        while True:
            # molalar
            for b0, b1 in breaks:
                if b0 - 120 <= t < b1:
                    TL.add(t, b1 - t); t = b1
            if t >= day_end - 200:
                break
            if batch_left <= 0:
                prog = rng.choice(list(weights), p=list(weights.values()))
                batch_left = int(rng.integers(2, 4)) if prog == 'PRG-DONER' else int(rng.integers(2, 7))
                if dd in chatter_days and prog != 'PRG-DONER' and not any(j['prog'] == 'PRG-DONER' and j['day'] == dd for j in jobs) and local(y, mo, dd, 13, 0) < t < local(y, mo, dd, 14, 0):
                    prog = 'PRG-DONER'; batch_left = 2
            p = P[prog]
            # yukleme / bosaltma
            load = float(rng.lognormal(math.log(200 if prog == 'PRG-DONER' else 85), 0.35))
            load = int(np.clip(load, 40, 420))
            TL.add(t, load)
            t += load
            # bu is icin ozel durum
            kind = None
            for (sd, sh, sm), k in special_jobs.items():
                st = local(y, mo, sd, sh, sm)
                if sd == dd and abs(t - st) < 400 and (sd, sh, sm) not in used_special and (k != 'breakage' or prog != 'PRG-DONER'):
                    kind = k; used_special.add((sd, sh, sm))
            need = 'D6' if prog == 'PRG-DONER' else 'D8'
            tool_change = need != current_tool
            pause = int(rng.uniform(90, 160)) if tool_change else int(rng.uniform(3, 12))
            if tool_change:
                current_tool = need
            ovr = {'override160': 1.6, 'override200': 2.0}.get(kind, 1.0)
            hold = None
            if kind is None and rng.random() < 0.04:
                hold = (int(rng.uniform(40, 200)), int(rng.uniform(8, 40)))
            r = job_rows(p, pause, ovr, hold)
            n = len(r['x'])
            tool = tool_state[need]
            jid = job_i
            jrec = dict(idx=jid, day=dd, prog=prog, start=t, end=t + n, status='completed', tool_id=tool['tool_id'],
                        special=kind, tool_change=tool_change, pause_s=pause, ovr=ovr, hold=hold,
                        density=float(rng.normal(1.0, 0.04)), quality='OK', defect=None)
            emit_end = n
            mods = dict()
            if kind in ('breakage', 'vacuum_trip'):
                cut = np.nonzero(r['mrr'] > 300)[0]
                kb = int(cut[int(len(cut) * rng.uniform(0.35, 0.65))])
                react = int(rng.uniform(25, 70)) if kind == 'breakage' else 6
                mods['k_event'] = kb
                mods['react'] = react
                stop = kb + react
                # operator: hold (breakage) / e-stop (vakum)
                st_code = 'HOLD' if kind == 'breakage' else 'ESTOP'
                stay = 15 if kind == 'breakage' else 20
                for k in r:
                    if k == 'state':
                        r[k] = np.concatenate([r[k][:stop], np.full(stay, st_code)])
                    elif k in ('vx', 'vy', 'vz', 'vcv', 'moving', 'mrr'):
                        r[k] = np.concatenate([r[k][:stop], np.zeros(stay, dtype=r[k].dtype)])
                    else:
                        r[k] = np.concatenate([r[k][:stop], np.repeat(r[k][stop - 1:stop], stay)])
                r['rpm'][stop:] = np.maximum(0, r['rpm'][stop - 1] - np.arange(stay) * 6000.0) if kind == 'breakage' else np.maximum(0, r['rpm'][stop - 1] - np.arange(stay) * 9000.0)
                n = len(r['x'])
                jrec['end'] = t + n
                jrec['status'] = 'aborted_tool_breakage' if kind == 'breakage' else 'aborted_estop_vacuum_loss'
                jrec['quality'] = 'NOK'
                jrec['defect'] = 'incomplete_cut' if kind == 'breakage' else 'part_shifted'
            jrec['n'] = n
            row_kw = dict(state=r['state'], job=jid, prog=prog, line=r['line'], x=r['x'], y=r['y'], z=r['z'], vx=np.abs(r['vx']),
                          vy=np.abs(r['vy']), vz=np.abs(r['vz']), vcv=r['vcv'], feed=r['feed'], ovr=r['ovr'], S=r['S'] * (r['rpm'] > 0) if False else r['S'],
                          moving=r['moving'], rpm=r['rpm'], mrr=r['mrr'], zmin=r['zmin'], pump=1)
            TL.add(t, n, **row_kw)
            ev(t, 'JOB_START', jid, program=p['name'])
            if len(np.nonzero(r['state'] == 'PAUSE')[0]):
                k0 = int(np.nonzero(r['state'] == 'PAUSE')[0][0])
                ev(t + k0, 'PAUSE_M00', jid, line=int(r['line'][k0]), tool_change=tool_change, duration_s=pause)
                ev(t + k0 + pause, 'RESUME', jid)
                if tool_change:
                    ev(t + k0 + 2, 'MANUAL_TOOL_CHANGE', jid, from_tool=('D8' if need == 'D6' else 'D6'), to_tool=need)
            if hold:
                ev(t + hold[0], 'FEED_HOLD', jid, reason='operator_check'); ev(t + hold[0] + hold[1], 'RESUME', jid)
            if kind == 'breakage':
                ev(t + mods['k_event'] + mods['react'], 'FEED_HOLD', jid, reason='operator_noticed_tool_breakage')
                ev(t + n, 'JOB_ABORT', jid, reason='tool_breakage')
            elif kind == 'vacuum_trip':
                ev(t + mods['k_event'], 'VACUUM_PUMP_TRIP', jid)
                ev(t + mods['k_event'] + mods['react'], 'ESTOP', jid, reason='operator_vacuum_loss')
                ev(t + n, 'JOB_ABORT', jid, reason='vacuum_loss')
            else:
                ev(t + n, 'JOB_END', jid, status='completed')
            jobs.append(jrec)
            job_mods[jid] = mods
            # takim asinmasi takibi (is sonunda)
            vol = float(r['mrr'].sum() / 1000.0)
            jrec['vol_cm3'] = vol
            tool['volume_cm3'] += vol * (0.15 if kind == 'breakage' else 1.0)
            t += n
            job_i += 1
            batch_left -= 1
            # is sonrasi bakim mudahaleleri
            if kind == 'breakage':
                TL.add(t, 25); t += 25
                remove_tool(need, t, 'broken'); nt = new_tool(need, t + 300, 'replace_broken')
                maint.append(dict(ts=t + 300, action='tool_replaced', by='operator', note=f"Kirik takim degistirildi -> {nt['tool_id']}"))
                ev(t + 300, 'TOOL_INSTALLED', None, tool_id=nt['tool_id'])
                TL.add(t, 360); t += 360
            elif kind == 'vacuum_trip':
                TL.add(t, 600)
                maint.append(dict(ts=t + 540, action='vacuum_pump_reset', by='bakim', note='Vakum pompasi termik atmis; resetlendi, hortum kontrol edildi'))
                ev(t + 540, 'VACUUM_PUMP_RESET', None)
                t += 600
            # asinma: operator degistirir mi?
            w_now = float(wear_curve(tool['volume_cm3'], tool['life_cm3']))
            if need == 'D8' and w_now >= tool['thr'] and kind != 'breakage':
                TL.add(t, 240)
                remove_tool('D8', t + 200, 'worn'); nt = new_tool('D8', t + 200, 'replace_worn')
                maint.append(dict(ts=t + 200, action='tool_replaced', by='operator', note=f"Asinmis takim (kenar kalitesi) degistirildi -> {nt['tool_id']}"))
                ev(t + 200, 'TOOL_INSTALLED', None, tool_id=nt['tool_id'])
                t += 240
            # collet sikilastirma
            if plan[('collet', 20)][1] <= t < plan[('collet', 20)][1] + 600 and not any(m['action'] == 'collet_tightened' for m in maint):
                maint.append(dict(ts=t + 60, action='collet_tightened', by='operator', note='Pens/somun gevsek bulundu, temizlendi ve sikildi'))
                TL.add(t, 300); t += 300
            if plan[('leak', 18)][1] <= t < plan[('leak', 18)][1] + 900 and not any(m['action'] == 'vacuum_seal_replaced' for m in maint):
                maint.append(dict(ts=t + 120, action='vacuum_seal_replaced', by='bakim', note='Vakum tablasi conta kacagi giderildi'))
                TL.add(t, 420); t += 420
        # gun sonu
        TL.add(t, max(0, day_end + 300 - t)); t = max(t, day_end + 300)
        ev(t, 'MACHINE_POWER_OFF')
    return TL, jobs, tools, events, maint, anomalies, job_mods, plan, (bearing_t0, bearing_t1, bearing_fix), chatter_days


if __name__ == '__main__':
    print('programlar simule ediliyor...', flush=True)
    P = load_programs()
    TL, jobs, tools, events, maint, anomalies, job_mods, plan, bear, chatter_days = build(P)
    df = TL.frame()
    print(len(df), 'saniye,', len(jobs), 'is', flush=True)
