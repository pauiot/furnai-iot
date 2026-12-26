"""Titresim dalga formu sentezi + ozellik cikarimi (Pi uzerindeki on isleme ile ayni).

Ivmeolcer: spindle govdesi, radyal eksen, fs=6400 Hz, pencere N=2048 (0.32 s), +-8 g, int16.
"""
import numpy as np

FS = 6400
N = 2048
FULL_SCALE_G = 8.0
LSB = FULL_SCALE_G / 32768.0
FREQ = np.fft.rfftfreq(N, 1 / FS)
TT = np.arange(N) / FS
BANDS = [(10, 250), (250, 750), (750, 1500), (1500, 3200)]
HANN = np.hanning(N)


def _band_noise(rng, B, rms, f_lo, f_hi, shape='flat', center=None, width=None):
    """B pencere icin bant sinirli gurultu, her satir icin hedef rms (B,)"""
    if shape == 'gauss':
        H = np.exp(-0.5 * ((FREQ - center) / width) ** 2)
    else:
        H = ((FREQ >= f_lo) & (FREQ <= f_hi)).astype(float)
    spec = (rng.standard_normal((B, len(FREQ))) + 1j * rng.standard_normal((B, len(FREQ)))) * H
    x = np.fft.irfft(spec, n=N, axis=1)
    s = x.std(axis=1, keepdims=True)
    s[s == 0] = 1
    return x / s * rms[:, None]


def synth(rng, p):
    """p: dict of (B,) arrays. Donus: (B,N) float g."""
    B = len(p['rpm'])
    fr = p['rpm'] / 60.0
    ph = rng.uniform(0, 2 * np.pi, (B, 8))
    t = TT[None, :] + rng.uniform(0, 1, (B, 1))  # pencere baslangic zamani rastgele
    x = np.zeros((B, N))
    on = fr > 1
    rr = (p['rpm'] / 18000.0) ** 2
    # 1x ve 2x (dengesizlik / hizalama)
    x += (0.06 * rr * p['imb'])[:, None] * np.sin(2 * np.pi * fr[:, None] * t + ph[:, :1])
    x += (0.025 * rr * (1 + 0.5 * (p['imb'] - 1)))[:, None] * np.sin(2 * np.pi * 2 * fr[:, None] * t + ph[:, 1:2])
    # dis gecis (2 agizli) harmonikleri, kesme kuvvetine orantili
    fz = 2 * fr
    for k, g in zip((1, 2, 3), (1.0, 0.45, 0.2)):
        amp = 0.0035 * p['force'] * g * (k * fz < FS / 2)
        x += amp[:, None] * np.sin(2 * np.pi * k * fz[:, None] * t + ph[:, 2 + k:3 + k])
    # takim asinmasi: ~1.1 kHz civarinda bant enerjisi
    wr = 0.0045 * p['force'] * np.clip(p['wear'], 0, 1.4) ** 2
    if (wr > 1e-4).any():
        x += _band_noise(rng, B, wr, 0, 0, 'gauss', 1100, 260)
    # chatter
    if (p['chatter'] > 0).any():
        fch = p['chatter_f'][:, None]
        am = 1 + 0.3 * np.sin(2 * np.pi * fz[:, None] * t)
        x += p['chatter'][:, None] * am * np.sin(2 * np.pi * fch * t + ph[:, 6:7])
    # rulman: BPFO darbe dizisi -> 2.6 kHz rezonans
    b = p['bearing']
    idx = np.nonzero((b > 0.01) & on)[0]
    if len(idx):
        bpfo = 5.6 * fr[idx]
        ti = t[idx]
        ph_b = (ti * bpfo[:, None]) % 1.0
        # her darbeden sonra gecen sure
        dt_since = ph_b / bpfo[:, None]
        amp_mod = 1 + 0.6 * np.sin(2 * np.pi * fr[idx][:, None] * ti)  # yuk bolgesi modulasyonu
        jitter = rng.uniform(0.6, 1.4, (len(idx), N))
        ring = np.exp(-dt_since / 0.00035) * np.sin(2 * np.pi * 2600 * dt_since)
        x[idx] += (3.0 * b[idx] ** 1.5)[:, None] * amp_mod * ring * jitter
        x[idx] += _band_noise(rng, len(idx), 0.15 * b[idx], 2000, 3200)
    # eksen hareketi (step motor / kizak)
    mv = 0.02 * (p['speed'] > 0.5) + 0.0004 * p['speed']  # speed: mm/s
    x += _band_noise(rng, B, mv, 30, 300)
    # vakum pompasi / toz emis motoru
    x += (0.015 * p['pump'])[:, None] * (np.sin(2 * np.pi * 48.5 * t + ph[:, 7:8]) + 0.5 * np.sin(2 * np.pi * 97 * t))
    # vakum kaybi: parca titresimi
    lk = p['leak_vib']
    if (lk > 0).any():
        x += _band_noise(rng, B, 0.25 * lk, 150, 900)
        hit = rng.random((B, N)) < (0.0008 * (lk > 0.6))[:, None]
        x += hit * rng.normal(0, 2.5, (B, N))
    # tekil darbe (takim kirilmasi)
    imp = p['impact'] > 0
    if imp.any():
        n0 = rng.integers(100, N - 600, B)
        dtk = (np.arange(N)[None, :] - n0[:, None]) / FS
        ringk = np.where(dtk >= 0, np.exp(-dtk / 0.004) * np.sin(2 * np.pi * 900 * dtk), 0)
        x += p['impact'][:, None] * ringk
    # zemin + sensor gurultusu
    x += rng.normal(0, 0.007, (B, N))
    # EMI: tek ornek sivri
    if (p['emi'] > 0).any():
        sp = rng.random((B, N)) < (0.002 * p['emi'])[:, None]
        x += sp * rng.choice([-1, 1], (B, N)) * rng.uniform(6, 12, (B, N))
    return x


def quantize(x):
    q = np.clip(np.round(x / LSB), -32768, 32767).astype(np.int16)
    return q


def features(q, rpm):
    """q: (B,N) int16 -> dict of (B,) ozellik. Pi'de calisacak kodla ayni."""
    x = q.astype(np.float64) * LSB
    x = x - x.mean(axis=1, keepdims=True)
    rms = np.sqrt((x ** 2).mean(1))
    peak = np.abs(x).max(1)
    m2 = (x ** 2).mean(1)
    kurt = (x ** 4).mean(1) / np.where(m2 > 0, m2 ** 2, 1)
    X = np.fft.rfft(x, axis=1)
    P = (np.abs(X) ** 2) / (N ** 2) * 2  # tek tarafli guc (Parseval: sum P ~ mean x^2)
    P[:, 0] /= 2
    out = dict(vib_rms_g=rms, vib_peak_g=peak, vib_crest=peak / np.where(rms > 0, rms, 1), vib_kurtosis=kurt)
    for lo, hi in BANDS:
        m = (FREQ >= lo) & (FREQ < hi)
        out[f'vib_band_{lo}_{hi}_g'] = np.sqrt(P[:, m].sum(1))
    tot = P[:, FREQ >= 10].sum(1)
    out['vib_centroid_hz'] = (P[:, FREQ >= 10] * FREQ[FREQ >= 10]).sum(1) / np.where(tot > 0, tot, 1)
    Xh = np.abs(np.fft.rfft(x * HANN, axis=1)) * 2 / HANN.sum()
    Xh[:, FREQ < 20] = 0
    out['vib_dom_freq_hz'] = FREQ[Xh.argmax(1)]
    k1 = np.clip(np.round(rpm / 60.0 / (FS / N)).astype(int), 0, len(FREQ) - 2)
    a1 = np.maximum(np.take_along_axis(Xh, k1[:, None], 1)[:, 0], np.take_along_axis(Xh, (k1 + 1)[:, None], 1)[:, 0])
    out['vib_1x_g'] = np.where(rpm > 60, a1, 0.0)
    return out
