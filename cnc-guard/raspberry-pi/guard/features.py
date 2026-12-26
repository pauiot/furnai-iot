"""Ozellik cikarimi: egitimde (PC) ve canli cikarimda (Pi) AYNI kod kullanilir.

Girdi: ayni saniyeye ait kontrolcu (ctrl) ve sensor (sens) mesajlari (dict).
Cikti: model girdileri ve baglam bilgisi.
"""
import math

# Autoencoder girdileri (sira onemli; scaler.json ile eslesir)
AE_FEATURES = [
    # baglam: makine ne yapiyor?
    'ctx_rpm_k', 'ctx_feed_k', 'ctx_vel_k', 'ctx_depth_mm',
    # olcumler: makine buna nasil tepki veriyor?
    'spindle_load_pct', 'spindle_current_a', 'spindle_power_kw', 'vacuum_abs_kpa',
    'log_vib_rms', 'log_vib_peak', 'vib_crest', 'log_vib_kurtosis',
    'log_band_10_250', 'log_band_250_750', 'log_band_750_1500', 'log_band_1500_3200',
    'vib_centroid_k', 'log_vib_1x',
]

# Kullaniciya aciklamada gosterilecek Turkce adlar
NAMES_TR = {
    'ctx_rpm_k': 'spindle devri', 'ctx_feed_k': 'programlanan ilerleme', 'ctx_vel_k': 'eksen hizi', 'ctx_depth_mm': 'kesim derinligi',
    'spindle_load_pct': 'spindle yuku', 'spindle_current_a': 'spindle akimi', 'spindle_power_kw': 'spindle gucu',
    'vacuum_abs_kpa': 'vakum', 'log_vib_rms': 'titresim RMS', 'log_vib_peak': 'titresim tepe', 'vib_crest': 'tepe faktoru',
    'log_vib_kurtosis': 'kurtosis (darbe)', 'log_band_10_250': 'titresim 10-250 Hz', 'log_band_250_750': 'titresim 250-750 Hz',
    'log_band_750_1500': 'titresim 750-1500 Hz (takim)', 'log_band_1500_3200': 'titresim 1.5-3.2 kHz (rulman)',
    'vib_centroid_k': 'spektral merkez', 'log_vib_1x': 'devir frekansi genligi (dengesizlik)',
}

VIB_KEYS = ['vib_rms_g', 'vib_peak_g', 'vib_crest', 'vib_kurtosis', 'vib_band_10_250_g', 'vib_band_250_750_g',
            'vib_band_750_1500_g', 'vib_band_1500_3200_g', 'vib_centroid_hz', 'vib_1x_g']


def _f(d, k, default=None):
    v = d.get(k) if d else None
    return default if v is None else float(v)


def _log(v, eps=1e-3):
    return math.log10(max(v, 0.0) + eps)


def in_cut(ctrl, sens):
    """Canli veriden 'kesim yapiliyor' baglami (etiket KULLANILMAZ)."""
    if not ctrl or not sens:
        return False
    return (ctrl.get('state') == 'RUN' and _f(ctrl, 'work_z', 99) < -0.2 and _f(sens, 'spindle_rpm', 0) > 1000)


def vib_ok(sens):
    return sens is not None and sens.get('sensor_status', 'OK') == 'OK' and all(sens.get(k) is not None for k in VIB_KEYS)


def ae_vector(ctrl, sens):
    """AE_FEATURES sirasinda liste. Eksik veri varsa None."""
    if not vib_ok(sens):
        return None
    vel = ctrl.get('vel_cv_mm_min')
    if vel is None:  # basit loglayicida hiz yok: programlanan ilerleme * hareket
        vel = _f(ctrl, 'feed_cmd_mm_min', 0) * (1 if ctrl.get('is_moving') else 0)
    x = {
        'ctx_rpm_k': _f(sens, 'spindle_rpm', 0) / 1000.0,
        'ctx_feed_k': _f(ctrl, 'feed_cmd_mm_min', 0) / 1000.0,
        'ctx_vel_k': float(vel) / 1000.0,
        'ctx_depth_mm': min(30.0, max(0.0, -_f(ctrl, 'work_z', 0))),
        'spindle_load_pct': _f(sens, 'spindle_load_pct', 0),
        'spindle_current_a': _f(sens, 'spindle_current_a', 0),
        'spindle_power_kw': _f(sens, 'spindle_power_kw', 0),
        'vacuum_abs_kpa': abs(_f(sens, 'vacuum_kpa', 0)),
        'log_vib_rms': _log(_f(sens, 'vib_rms_g')),
        'log_vib_peak': _log(_f(sens, 'vib_peak_g')),
        'vib_crest': _f(sens, 'vib_crest'),
        'log_vib_kurtosis': _log(_f(sens, 'vib_kurtosis')),
        'log_band_10_250': _log(_f(sens, 'vib_band_10_250_g')),
        'log_band_250_750': _log(_f(sens, 'vib_band_250_750_g')),
        'log_band_750_1500': _log(_f(sens, 'vib_band_750_1500_g')),
        'log_band_1500_3200': _log(_f(sens, 'vib_band_1500_3200_g')),
        'vib_centroid_k': _f(sens, 'vib_centroid_hz') / 1000.0,
        'log_vib_1x': _log(_f(sens, 'vib_1x_g')),
    }
    return [x[k] for k in AE_FEATURES]


class ThermalState:
    """Spindle gucunun zaman-duyarli ustel ortalamalari (isil model girdisi).

    Sicaklik, guce aninda degil gecikmeli tepki verir; farkli zaman sabitli
    ortalamalar bu gecikmeyi temsil eder. Veri boslugunda (gece) ortalamalar soner.
    """
    TAUS = (120.0, 600.0, 1800.0, 3600.0)

    def __init__(self):
        self.ema = [0.0] * len(self.TAUS)
        self.on_ema = 0.0
        self.last_ts = None

    def update(self, ts_ms, power_kw, spindle_on):
        dt = 1.0 if self.last_ts is None else max(0.0, (ts_ms - self.last_ts) / 1000.0)
        self.last_ts = ts_ms
        for i, tau in enumerate(self.TAUS):
            a = 1 - math.exp(-dt / tau)
            self.ema[i] += a * (power_kw - self.ema[i])
        a = 1 - math.exp(-dt / 1800.0)
        self.on_ema += a * ((1.0 if spindle_on else 0.0) - self.on_ema)
        return self.vector()

    def vector(self):
        return list(self.ema) + [self.on_ema]


THERMAL_FEATURES = ['p_ema_2m', 'p_ema_10m', 'p_ema_30m', 'p_ema_60m', 'on_ema_30m']
