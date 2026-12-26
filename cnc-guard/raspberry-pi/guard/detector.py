"""CNC-Guard dedektoru: her saniye icin kontrolcu + sensor mesajini alir, karar uretir.

Katmanlar:
  0  Veri / sensor sagligi kurallari (bozuk veri modele girmez)
  1  TinyML autoencoder (INT8 LiteRT; yoksa numpy yedek) -> anomali skoru + aciklama
  2  Isil model: beklenen sicaklik artisi vs olculen (fan / sogutma sorunlari)
  3  Saglik gostergeleri: takim yuk orani (program satirina gore), rulman bandi orani
  4  Alarm mantigi: kalicilik filtresi, seviye (bilgi / uyari / kritik), olay uretimi

Ayni sinif hem canli serviste (service.py) hem cevrimdisi degerlendirmede kullanilir.
"""
import json, math, os
from collections import deque

import numpy as np

from .features import AE_FEATURES, NAMES_TR, ThermalState, ae_vector, in_cut, vib_ok


class AEModel:
    def __init__(self, model_dir, backend='auto'):
        sc = json.load(open(os.path.join(model_dir, 'scaler.json')))
        self.mu = np.array(sc['mean'], np.float32)
        self.sd = np.array(sc['std'], np.float32)
        self.backend = None
        if backend in ('auto', 'litert'):
            try:
                from ai_edge_litert.interpreter import Interpreter
                self.it = Interpreter(model_path=os.path.join(model_dir, 'ae_int8.tflite'), num_threads=1)
                self.it.allocate_tensors()
                self.ii = self.it.get_input_details()[0]['index']
                self.oo = self.it.get_output_details()[0]['index']
                self.backend = 'litert_int8'
            except Exception:
                if backend == 'litert':
                    raise
        if self.backend is None:
            w = np.load(os.path.join(model_dir, 'ae_float.npz'))
            n = len([k for k in w.files if k.startswith('w')])
            self.layers = [(w[f'w{i}'], w[f'b{i}']) for i in range(n)]
            self.backend = 'numpy_float'

    def recon(self, x):
        z = ((np.asarray(x, np.float32) - self.mu) / self.sd).astype(np.float32)
        if self.backend == 'litert_int8':
            self.it.set_tensor(self.ii, z[None, :])
            self.it.invoke()
            r = self.it.get_tensor(self.oo)[0]
        else:
            h = z
            for i, (W, b) in enumerate(self.layers):
                h = h @ W + b
                if i < len(self.layers) - 1:
                    h = np.maximum(h, 0)
            r = h
        return z, r


class Detector:
    LEVELS = {0: 'normal', 1: 'bilgi', 2: 'uyari', 3: 'kritik'}
    HOLD_S = 60

    def __init__(self, model_dir, backend='auto', thresholds=None):
        self.ae = AEModel(model_dir, backend)
        th = json.load(open(os.path.join(model_dir, 'thermal.json')))
        self.th_coef = np.array(th['coef'])
        bl = json.load(open(os.path.join(model_dir, 'baselines.json')))
        self.line_load = bl['line_load_median']
        self.prog_load = bl['program_load_median']
        self.bear_base = {int(k): v for k, v in bl['bearing_band_median_by_rpm_k'].items()}
        tp = os.path.join(model_dir, 'thresholds.json')
        self.thr = thresholds or (json.load(open(tp)) if os.path.exists(tp) else None)
        self.thermal = ThermalState()
        self.th_first = True
        self.th_valid_after = 0
        self._last_ts = None
        self.ae_ema = None
        self.ae_hist = deque(maxlen=10)
        self.th_res_ema = 0.0
        self.th_hist = deque(maxlen=120)
        self.tool_ratio_ema = None
        self.bear_ema = None
        self.temp_prev = None
        self.temp_same = 0
        self.last_seq = None
        self.last_boot = None
        self.active = {}   # aktif alarmlar: tip -> baslangic ts
        self.latch = {}    # tip -> (son tetiklenme ts, seviye, bilgi)
        self.vac_low = 0
        self.vac_ok_seen = False
        self.noload = 0

    def _reset_short_memory(self):
        self.ae_ema = None
        self.ae_hist.clear()
        self.th_hist.clear()
        self.th_res_ema = 0.0
        self.noload = 0
        self.vac_low = 0
        self.vac_ok_seen = False
        self.temp_same = 0
        self.temp_prev = None
        self.latch.clear()

    # ----------------------------------------------------------- olaylar
    def on_event(self, ev):
        if ev.get('event_type') == 'TOOL_INSTALLED':
            self.tool_ratio_ema = None  # yeni takim: takim gostergesi sifirlanir

    # ----------------------------------------------------------- ana adim
    def step(self, ctrl, sens):
        ts = int((sens or ctrl)['ts_ms'])
        if getattr(self, '_last_ts', None) is not None and ts - self._last_ts > 600_000:
            self._reset_short_memory()  # 10 dk'dan uzun bosluk (gece, uzun durus): kisa sureli gecmisi unut
        self._last_ts = ts
        out = dict(ts_ms=ts, ts_utc=(sens or ctrl).get('ts_utc'), job_id=ctrl.get('job_id') if ctrl else None,
                   program_id=ctrl.get('program_id') if ctrl else None, state=ctrl.get('state') if ctrl else None,
                   in_cut=False, flags=[], ae_score=None, ae_score_ema=None, ae_top=None, temp_resid_c=None,
                   tool_load_ratio=None, bearing_ratio=None, level=0, alarms=[])
        if sens is None:
            out['flags'].append('SENSOR_VERISI_YOK')
            return out
        # --- Katman 0: veri ve sensor sagligi
        seq, boot = sens.get('seq'), sens.get('boot_id')
        if self.last_boot is not None and boot != self.last_boot:
            out['flags'].append('DUGUM_YENIDEN_BASLADI')
        elif self.last_seq is not None and seq is not None and seq != self.last_seq + 1:
            out['flags'].append('VERI_BOSLUGU')
        self.last_seq, self.last_boot = seq, boot
        if not vib_ok(sens):
            out['flags'].append('TITRESIM_SENSORU_HATA')
        rpm = float(sens.get('spindle_rpm') or 0)
        spin = rpm > 1000
        T = sens.get('spindle_temp_c')
        if T is not None and self.temp_prev is not None and abs(T - self.temp_prev) < 1e-6 and spin:
            self.temp_same += 1
        else:
            self.temp_same = 0
        self.temp_prev = T
        temp_stuck = self.temp_same >= 120
        if temp_stuck:
            out['flags'].append('SICAKLIK_SENSORU_DONUK')
        emi = vib_ok(sens) and float(sens['vib_crest']) > 10 and float(sens['vib_rms_g']) < 1.0 and float(sens['vib_kurtosis']) > 20
        if emi:
            out['flags'].append('TITRESIM_SIVRI_TEPE_SUPHESI')

        # --- Katman 2: isil model (her saniye, kesim sart degil)
        tv = self.thermal.update(ts, float(sens.get('spindle_power_kw') or 0), spin)
        if T is not None and sens.get('ambient_temp_c') is not None and not temp_stuck:
            pred = float(np.dot(np.r_[tv, 1.0], self.th_coef))
            res = (T - sens['ambient_temp_c']) - pred
            if self.th_first:   # spindle zaten sicakken baslandi: gecmis guc bilinmiyor, isil model 2 saat bekler
                self.th_first = False
                self.th_valid_after = ts + 7_200_000 if res > 3.0 else ts
            self.th_res_ema += 0.05 * (res - self.th_res_ema)
            if ts >= self.th_valid_after:
                out['temp_resid_c'] = round(self.th_res_ema, 3)

        cut = in_cut(ctrl, sens)
        out['in_cut'] = cut
        # --- Katman 1: autoencoder (yalniz kesim sirasinda ve veri saglikliyken)
        if cut and 'TITRESIM_SENSORU_HATA' not in out['flags']:
            x = ae_vector(ctrl, sens)
            z, r = self.ae.recon(x)
            err = (r - z) ** 2
            s = float(err.mean())
            if emi:  # sivri tepe suphesinde titresim tepe/kurtosis katkisini cikar
                keep = [i for i, k in enumerate(AE_FEATURES) if k not in ('log_vib_peak', 'vib_crest', 'log_vib_kurtosis')]
                s = float(err[keep].mean())
            self.ae_ema = s if self.ae_ema is None else self.ae_ema + 0.3 * (s - self.ae_ema)
            out['ae_score'] = round(s, 4)
            out['ae_score_ema'] = round(self.ae_ema, 4)
            top = np.argsort(err)[::-1][:3]
            out['ae_top'] = [dict(feature=AE_FEATURES[i], ad=NAMES_TR[AE_FEATURES[i]], katki=round(float(err[i] / max(err.sum(), 1e-9)), 2),
                                  yon='yuksek' if r[i] < z[i] else 'dusuk') for i in top]
            # --- Katman 3: saglik gostergeleri
            prog = ctrl.get('program_id')
            ln = ctrl.get('gcode_line')
            base = None
            if prog in self.line_load and ln is not None:
                base = self.line_load[prog].get(str(int(ln)))
            if base is None:
                base = self.prog_load.get(prog)
            load = float(sens.get('spindle_load_pct') or 0)
            if base and base > 5 and load > 5:
                ratio = load / base
                self.tool_ratio_ema = ratio if self.tool_ratio_ema is None else self.tool_ratio_ema + 0.01 * (ratio - self.tool_ratio_ema)
            bb = self.bear_base.get(int(round(rpm / 1000)))
            if bb:
                br = float(sens['vib_band_1500_3200_g']) / bb
                self.bear_ema = br if self.bear_ema is None else self.bear_ema + 0.005 * (br - self.bear_ema)
        out['tool_load_ratio'] = None if self.tool_ratio_ema is None else round(self.tool_ratio_ema, 3)
        out['bearing_ratio'] = None if self.bear_ema is None else round(self.bear_ema, 3)

        # --- Katman 4: alarm mantigi
        if self.thr:
            self._alarms(out, sens, ctrl, cut, spin)
        return out

    def _alarms(self, out, sens, ctrl, cut, spin):
        t = self.thr
        lv = 0
        al = []
        # AE: kalicilik (son 10 kesim saniyesinin 7'si esik ustu)
        if cut and out['ae_score_ema'] is not None:
            self.ae_hist.append(out['ae_score_ema'] > t['ae_warn'])
            if sum(self.ae_hist) >= 7:
                sev = 3 if out['ae_score_ema'] > t['ae_crit'] else 2
                al.append(('ANORMAL_CALISMA', sev, out['ae_top']))
        # ani kesim kaybi (takim kirilmasi supheli): kesim baglaminda yuk bosta seviyesinde
        prog, ln = (ctrl or {}).get('program_id'), (ctrl or {}).get('gcode_line')
        base = self.line_load.get(prog, {}).get(str(int(ln))) if (prog in self.line_load and ln is not None) else None
        if cut and base and base > 10:
            self.noload = self.noload + 1 if float(sens.get('spindle_load_pct') or 0) < 0.45 * base else 0
        elif not cut:
            self.noload = 0
        if self.noload >= 5:  # 5 kesim saniyesi ust uste
            al.append(('KESIM_YUKU_YOK_TAKIM_KIRIK_SUPHESI', 3, None))
        # vakum
        if out['state'] in ('RUN', 'PAUSE', 'HOLD', 'ESTOP') and sens.get('vacuum_kpa') is not None:
            v = float(sens['vacuum_kpa'])
            if v < t['vacuum_warn_kpa'] - 5:
                self.vac_ok_seen = True  # vakum bu iste yerlesti
            self.vac_low = self.vac_low + 1 if (self.vac_ok_seen and v > t['vacuum_warn_kpa']) else 0
            if self.vac_low >= 3:
                al.append(('VAKUM_DUSUK', 3 if v > -30 else 2, round(v, 1)))
        else:
            self.vac_ok_seen = False; self.vac_low = 0
        # isil artik
        if out['temp_resid_c'] is not None and spin:
            self.th_hist.append(out['temp_resid_c'] > t['temp_resid_warn_c'])
            if sum(self.th_hist) >= 100:
                al.append(('SPINDLE_SOGUTMA_SORUNU', 3 if out['temp_resid_c'] > t['temp_resid_crit_c'] else 2, out['temp_resid_c']))
        # saglik gostergeleri (bakim bilgisi)
        if out['tool_load_ratio'] and out['tool_load_ratio'] > t['tool_ratio_warn']:
            al.append(('TAKIM_ASINMASI_OLASI', 1, out['tool_load_ratio']))
        if out['bearing_ratio'] and out['bearing_ratio'] > t['bearing_ratio_warn']:
            al.append(('RULMAN_BOZULMASI_OLASI', 2 if out['bearing_ratio'] > t['bearing_ratio_crit'] else 1, out['bearing_ratio']))
        for f in out['flags']:
            al.append((f, 1, None))
        # histerezis: alarm son tetiklenmesinden sonra HOLD_S saniye acik kalir (yanip sonmeyi onler)
        ts = out['ts_ms']
        for name, sev, info in al:
            prev = self.latch.get(name)
            self.latch[name] = (ts, max(sev, prev[1]) if prev and ts - prev[0] <= self.HOLD_S * 1000 else sev, info if info is not None else (prev[2] if prev else None))
        for name in list(self.latch):
            if ts - self.latch[name][0] > self.HOLD_S * 1000:
                del self.latch[name]
        for name, (t_, sev, info) in self.latch.items():
            lv = max(lv, sev)
        out['level'] = lv
        out['alarms'] = [dict(tip=n, seviye=self.LEVELS[s], bilgi=i) for n, (t_, s, i) in sorted(self.latch.items())]
        # olay uretimi: alarm basladi / bitti
        now = {a['tip'] for a in out['alarms']}
        out['alarm_started'] = sorted(now - set(self.active))
        out['alarm_ended'] = sorted(set(self.active) - now)
        for n in out['alarm_started']:
            self.active[n] = out['ts_ms']
        for n in out['alarm_ended']:
            self.active.pop(n, None)
