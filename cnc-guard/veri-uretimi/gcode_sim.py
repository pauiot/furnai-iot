"""G-code zamanlama + malzeme kaldirma simulatoru (Mach3 benzeri, 3 eksen).

Cikti: 100 Hz (10 ms) zaman serisi: konum, hiz, satir, F, S, durum, MRR.
Mach3 profilindeki gercek eksen limitleri kullanilir (CSV taramasindan):
  X/Y: 116.7 mm/s, 1500 mm/s^2 ; Z: 25 mm/s, 700 mm/s^2
"""
import re, math
import numpy as np

AX_VMAX = np.array([116.7, 116.7, 25.0])
AX_ACC = np.array([1500.0, 1500.0, 700.0])
DT = 0.01


def _strip(line):
    return re.sub(r'\(.*?\)', '', line).split(';')[0].upper().strip()


def parse(text):
    """G-code -> hareket/eylem listesi. Satir numarasi 1 tabanli (Mach3 OEMDRO:816 ile ayni)."""
    ops = []
    pos = np.zeros(3)
    mode = 0
    F = 1000.0
    S = 0
    absolute = True
    ij_incremental = True
    for ln, raw in enumerate(text.splitlines(), start=1):
        l = _strip(raw)
        if not l:
            continue
        l = re.sub(r'^N\d+', '', l)
        words = re.findall(r'([A-Z])\s*(-?\d*\.?\d+)', l)
        g = [float(v) for k, v in words if k == 'G']
        m = [int(float(v)) for k, v in words if k == 'M']
        vals = {k: float(v) for k, v in words if k not in 'GMN'}
        if 90 in g: absolute = True
        if 91 in g: absolute = False
        if 91.1 in g: ij_incremental = True
        if 'F' in vals: F = vals['F']
        if 'S' in vals: S = int(vals['S'])
        if 4 in g:
            ops.append(('dwell', ln, vals.get('P', 0.0)))
            continue
        for gm in g:
            if gm in (0, 1, 2, 3): mode = int(gm)
        if 'S' in vals and not m:
            ops.append(('spindle_cmd', ln, S))
        for mm in m:
            if mm in (3, 4):
                ops.append(('spindle_on', ln, S))
            elif mm == 5:
                ops.append(('spindle_off', ln, 0))
            elif mm in (0, 1, 6):
                ops.append(('pause', ln, mm))
            elif mm in (2, 30):
                ops.append(('end', ln, mm))
        tgt = pos.copy()
        moved = False
        for i, a in enumerate('XYZ'):
            if a in vals:
                tgt[i] = vals[a] if absolute else pos[i] + vals[a]
                moved = True
        if not moved:
            continue
        if mode in (2, 3) and ('I' in vals or 'J' in vals):
            c = pos[:2] + np.array([vals.get('I', 0.0), vals.get('J', 0.0)])
            r = np.linalg.norm(pos[:2] - c)
            a0 = math.atan2(pos[1] - c[1], pos[0] - c[0])
            a1 = math.atan2(tgt[1] - c[1], tgt[0] - c[0])
            cw = mode == 2
            if cw:
                sweep = (a0 - a1) % (2 * math.pi)
                if sweep < 1e-9: sweep = 2 * math.pi
                sweep = -sweep
            else:
                sweep = (a1 - a0) % (2 * math.pi)
                if sweep < 1e-9: sweep = 2 * math.pi
            n = max(4, int(abs(sweep) * r / 1.0))
            for k in range(1, n + 1):
                ang = a0 + sweep * k / n
                p = np.array([c[0] + r * math.cos(ang), c[1] + r * math.sin(ang), pos[2] + (tgt[2] - pos[2]) * k / n])
                ops.append(('move', ln, (None, p), F, False))
            pos = tgt
            continue
        ops.append(('move', ln, (pos.copy(), tgt.copy()), F, mode == 0))
        pos = tgt
    # duzelt: yay parcalarinda bas noktasi
    fixed = []
    last = np.zeros(3)
    for op in ops:
        if op[0] == 'move':
            (a, b), f, rapid = op[2], op[3], op[4]
            fixed.append(('move', op[1], (last.copy(), np.array(b)), f, rapid))
            last = np.array(b)
        else:
            fixed.append(op)
    return fixed


def plan(moves):
    """moves: list of (start,end,feed_mm_min,rapid). Trapez + kose hizi (CV benzeri)."""
    n = len(moves)
    L = np.zeros(n); vmax = np.zeros(n); acc = np.zeros(n); u = np.zeros((n, 3))
    for i, (a, b, f, rapid) in enumerate(moves):
        d = b - a
        L[i] = np.linalg.norm(d)
        if L[i] < 1e-9:
            continue
        u[i] = d / L[i]
        with np.errstate(divide='ignore'):
            vlim = np.min(np.where(np.abs(u[i]) > 1e-9, AX_VMAX / np.abs(u[i]), np.inf))
            alim = np.min(np.where(np.abs(u[i]) > 1e-9, AX_ACC / np.abs(u[i]), np.inf))
        vmax[i] = vlim if rapid else min(f / 60.0, vlim)
        acc[i] = alim
    vj = np.zeros(n + 1)
    for i in range(1, n):
        if L[i - 1] < 1e-9 or L[i] < 1e-9:
            continue
        c = float(np.dot(u[i - 1], u[i]))
        if moves[i - 1][3] or moves[i][3]:
            c = c if c > 0.999 else 0.0
        vj[i] = min(vmax[i - 1], vmax[i]) * max(0.0, c) ** 4
    for i in range(n):  # ileri
        vj[i + 1] = min(vj[i + 1], math.sqrt(vj[i] ** 2 + 2 * acc[i] * L[i]) if acc[i] > 0 else 0)
    for i in range(n - 1, -1, -1):  # geri
        vj[i] = min(vj[i], math.sqrt(vj[i + 1] ** 2 + 2 * acc[i] * L[i]) if acc[i] > 0 else 0)
    return L, vmax, acc, u, vj


def seg_profile(L, v0, v1, vm, a):
    """trapez profil: (t1,t2,t3,vpeak) ivmelenme/sabit/yavaslama sureleri"""
    if L <= 0 or a <= 0:
        return 0, 0, 0, 0
    vp = min(vm, math.sqrt(max(0.0, (2 * a * L + v0 ** 2 + v1 ** 2) / 2)))
    d1 = (vp ** 2 - v0 ** 2) / (2 * a)
    d3 = (vp ** 2 - v1 ** 2) / (2 * a)
    d2 = max(0.0, L - d1 - d3)
    return (vp - v0) / a, d2 / vp if vp > 0 else 0, (vp - v1) / a, vp


def simulate(text, pause_durations=None, spinup_s=3.0, material=None, tool_d=8.0, grid=1.0):
    """Programi simule et. pause_durations: her M00/M01/M06 icin bekleme (s).
    material: dict(x0,x1,y0,y1) ust yuzey z=0. Doner: dict of arrays @100Hz."""
    ops = parse(text)
    pause_durations = list(pause_durations or [])
    out = {k: [] for k in ('t', 'x', 'y', 'z', 'line', 'feed', 'S', 'spindle', 'state')}
    t = 0.0
    pos = np.zeros(3)
    S = 0; spindle = 0; feed = 0.0
    # hareketleri ardışık bloklara grupla (aradaki eylemler bloklari keser)
    i = 0
    def emit(tt, p, line, st):
        out['t'].append(tt); out['x'].append(p[0]); out['y'].append(p[1]); out['z'].append(p[2])
        out['line'].append(line); out['feed'].append(feed); out['S'].append(S); out['spindle'].append(spindle); out['state'].append(st)
    cur_line = ops[0][1] if ops else 1
    while i < len(ops):
        op = ops[i]
        if op[0] != 'move':
            cur_line = op[1]
            if op[0] == 'dwell':
                for k in range(int(round(op[2] / DT))):
                    emit(t, pos, cur_line, 'RUN'); t += DT
            elif op[0] in ('spindle_on',):
                S = op[2]; spindle = 1
                emit(t, pos, cur_line, 'RUN'); t += DT
            elif op[0] == 'spindle_cmd':
                S = op[2]
            elif op[0] == 'spindle_off':
                spindle = 0
                emit(t, pos, cur_line, 'RUN'); t += DT
            elif op[0] == 'pause':
                dur = pause_durations.pop(0) if pause_durations else 5.0
                for k in range(int(round(dur / DT))):
                    emit(t, pos, cur_line, 'PAUSE'); t += DT
            elif op[0] == 'end':
                emit(t, pos, cur_line, 'END'); t += DT
                break
            i += 1
            continue
        j = i
        blk = []
        while j < len(ops) and ops[j][0] == 'move':
            a, b = ops[j][2]
            blk.append((a, b, ops[j][3], ops[j][4], ops[j][1]))
            j += 1
        L, vm, acc, u, vj = plan([(a, b, f, r) for a, b, f, r, _ in blk])
        for k, (a, b, f, r, line) in enumerate(blk):
            if L[k] < 1e-9:
                continue
            feed = 7002.0 if r else f
            t1, t2, t3, vp = seg_profile(L[k], vj[k], vj[k + 1], vm[k], acc[k])
            T = t1 + t2 + t3
            ns = max(1, int(round(T / DT)))
            tt = (np.arange(ns) + 1) * (T / ns)
            v0, v1, A = vj[k], vj[k + 1], acc[k]
            s = np.where(tt <= t1, v0 * tt + 0.5 * A * tt ** 2,
                np.where(tt <= t1 + t2, (v0 * t1 + 0.5 * A * t1 ** 2) + vp * (tt - t1),
                         (v0 * t1 + 0.5 * A * t1 ** 2) + vp * t2 + vp * (tt - t1 - t2) - 0.5 * A * (tt - t1 - t2) ** 2))
            s = np.clip(s, 0, L[k])
            for q in range(ns):
                p = a + u[k] * s[q]
                emit(t, p, line, 'RUN'); t += DT
            pos = b.copy()
            cur_line = line
        i = j
    d = {k: np.array(v) for k, v in out.items()}
    d['t'] = np.arange(len(d['x'])) * DT
    # hizlar
    for a in 'xyz':
        d['v' + a] = np.gradient(d[a], DT) * 60.0  # mm/dk
    d['vcv'] = np.sqrt(d['vx'] ** 2 + d['vy'] ** 2 + d['vz'] ** 2)
    d['moving'] = (d['vcv'] > 1.0).astype(np.int8)
    # spindle gercek devir (rampa)
    rpm = np.zeros(len(d['t']))
    target = d['S'] * d['spindle']
    r = 0.0
    step = (24000 / spinup_s) * DT
    for q in range(len(rpm)):
        r = min(target[q], r + step) if target[q] >= r else max(target[q], r - step * 1.5)
        rpm[q] = r
    d['rpm'] = rpm
    d['mrr'] = removal(d, material, tool_d, grid) if material else np.zeros(len(d['t']))
    return d


def removal(d, mat, tool_d, grid):
    """Yukseklik haritasi ile kaldirilan hacim (mm^3/s) @100Hz."""
    x0, x1, y0, y1 = mat['x0'], mat['x1'], mat['y0'], mat['y1']
    nx = int((x1 - x0) / grid) + 1; ny = int((y1 - y0) / grid) + 1
    H = np.zeros((ny, nx), dtype=np.float32)  # ust yuzey z=0 (altta tabla/spoilboard da MDF)
    r = tool_d / 2
    k = int(math.ceil(r / grid))
    oy, ox = np.mgrid[-k:k + 1, -k:k + 1]
    disk = (ox ** 2 + oy ** 2) * grid ** 2 <= r ** 2
    dy, dx = oy[disk], ox[disk]
    mrr = np.zeros(len(d['t']))
    xs, ys, zs = d['x'], d['y'], d['z']
    cell = grid * grid
    for q in np.nonzero(zs < 0)[0]:
        ci = int(round((xs[q] - x0) / grid)); cj = int(round((ys[q] - y0) / grid))
        ii = ci + dx; jj = cj + dy
        ok = (ii >= 0) & (ii < nx) & (jj >= 0) & (jj < ny)
        ii, jj = ii[ok], jj[ok]
        h = H[jj, ii]
        z = zs[q]
        cut = h - z
        cut[cut < 0] = 0
        if cut.any():
            mrr[q] = cut.sum() * cell / DT
            H[jj, ii] = np.minimum(h, z)
    return mrr


def bbox_material(d, margin=6.0):
    m = d['z'] < 0
    return dict(x0=d['x'][m].min() - margin, x1=d['x'][m].max() + margin, y0=d['y'][m].min() - margin, y1=d['y'][m].max() + margin)
