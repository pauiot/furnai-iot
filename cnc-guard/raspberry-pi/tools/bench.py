#!/usr/bin/env python3
"""Pi uzerinde model ve dedektor hizini olcer.

  python3 tools/bench.py --models models --db data/cnc_digital_twin.sqlite
"""
import argparse, os, sqlite3, sys, time, resource
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import numpy as np
from guard.detector import Detector, AEModel


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--models', default='models')
    ap.add_argument('--db', default='data/cnc_digital_twin.sqlite')
    ap.add_argument('--n', type=int, default=3000)
    a = ap.parse_args()
    con = sqlite3.connect(f'file:{a.db}?mode=ro', uri=True)
    con.row_factory = sqlite3.Row
    q = """SELECT c.*, s.spindle_rpm, s.spindle_power_kw, s.spindle_load_pct, s.spindle_current_a, s.spindle_temp_c, s.ambient_temp_c, s.vacuum_kpa,
                  s.vib_rms_g, s.vib_peak_g, s.vib_crest, s.vib_kurtosis, s.vib_band_10_250_g, s.vib_band_250_750_g, s.vib_band_750_1500_g,
                  s.vib_band_1500_3200_g, s.vib_centroid_hz, s.vib_1x_g, s.sensor_status, s.seq, s.boot_id
           FROM controller_telemetry c JOIN sensor_telemetry s USING (ts_ms) WHERE c.state='RUN' AND c.work_z < -1 LIMIT ?"""
    rows = [dict(r) for r in con.execute(q, (a.n,))]
    for backend in ('litert', 'numpy'):
        try:
            m = AEModel(a.models, backend)
        except Exception as e:
            print(f'{backend}: kullanilamiyor ({e})'); continue
        x = np.zeros(len(m.mu), np.float32) + m.mu
        t0 = time.perf_counter()
        for _ in range(a.n):
            m.recon(x)
        print(f'{m.backend:12s} model cikarimi: {(time.perf_counter() - t0) / a.n * 1e6:7.1f} us')
    det = Detector(a.models)
    t0 = time.perf_counter()
    for r in rows:
        det.step(r, r)
    print(f'tam dedektor adimi ({det.ae.backend}): {(time.perf_counter() - t0) / len(rows) * 1e6:.1f} us  (1 Hz veri icin butce 1.000.000 us)')
    print(f'model dosyasi: {os.path.getsize(os.path.join(a.models, "ae_int8.tflite"))} bayt, en yuksek RAM: {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.0f} MB')


if __name__ == '__main__':
    main()
