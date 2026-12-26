#!/usr/bin/env python3
"""CNC-Guard model egitimi (PC'de calisir, Pi'de degil).

Cikti (models/ klasoru):
  ae_int8.tflite        TinyML autoencoder (INT8, LiteRT)
  ae_float.npz          ayni modelin agirliklari (numpy yedek calistirici icin)
  scaler.json           ozellik ortalama / std
  thermal.json          isil model katsayilari (beklenen sicaklik artisi)
  baselines.json        program+satir bazli normal yuk, rulman bandi taban degeri
  train_report.json     egitim ozeti

Kullanim: python3 ml/train.py --db data/cnc_digital_twin.sqlite --out models
"""
import argparse, json, os, sqlite3, sys, time
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from guard.features import AE_FEATURES, ThermalState, THERMAL_FEATURES, ae_vector, in_cut  # noqa: E402

CTRL = ['ts_ms', 'state', 'program_id', 'gcode_line', 'work_z', 'vel_cv_mm_min', 'feed_cmd_mm_min', 'feed_override_pct', 'spindle_cmd_rpm', 'is_moving']
SENS = ['spindle_rpm', 'spindle_power_kw', 'spindle_load_pct', 'spindle_current_a', 'spindle_temp_c', 'ambient_temp_c', 'vacuum_kpa',
        'vib_rms_g', 'vib_peak_g', 'vib_crest', 'vib_kurtosis', 'vib_band_10_250_g', 'vib_band_250_750_g', 'vib_band_750_1500_g',
        'vib_band_1500_3200_g', 'vib_centroid_hz', 'vib_1x_g', 'sensor_status']


def load(db):
    con = sqlite3.connect(db)
    q = f"""SELECT {','.join('c.' + c for c in CTRL)}, {','.join('s.' + c for c in SENS)},
                   l.split, l.is_anomaly, l.anomaly_type, l.is_cutting
            FROM controller_telemetry c JOIN sensor_telemetry s ON s.ts_ms = c.ts_ms JOIN labels l ON l.ts_ms = c.ts_ms
            ORDER BY c.ts_ms"""
    return pd.read_sql(q, con)


def build_features(df):
    recs = df.to_dict('records')
    X = np.full((len(recs), len(AE_FEATURES)), np.nan, dtype=np.float32)
    TH = np.zeros((len(recs), len(THERMAL_FEATURES)), dtype=np.float32)
    cut = np.zeros(len(recs), bool)
    th = ThermalState()
    for i, r in enumerate(recs):
        v = ae_vector(r, r)
        if v is not None:
            X[i] = v
        cut[i] = in_cut(r, r)
        TH[i] = th.update(r['ts_ms'], r['spindle_power_kw'] or 0.0, (r['spindle_rpm'] or 0) > 1000)
    return X, TH, cut


def make_ae(n):
    import tensorflow as tf
    inp = tf.keras.Input(shape=(n,))
    h = tf.keras.layers.Dense(16, activation='relu')(inp)
    h = tf.keras.layers.Dense(8, activation='relu')(h)
    z = tf.keras.layers.Dense(4, activation='relu', name='code')(h)
    h = tf.keras.layers.Dense(8, activation='relu')(z)
    h = tf.keras.layers.Dense(16, activation='relu')(h)
    out = tf.keras.layers.Dense(n, activation='linear')(h)
    m = tf.keras.Model(inp, out)
    m.compile(optimizer=tf.keras.optimizers.Adam(1e-3), loss='mse')
    return m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', default='data/cnc_digital_twin.sqlite')
    ap.add_argument('--out', default='models')
    ap.add_argument('--epochs', type=int, default=60)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    import tensorflow as tf
    tf.random.set_seed(7); np.random.seed(7)

    t0 = time.time()
    df = load(a.db)
    X, TH, cut = build_features(df)
    ok = ~np.isnan(X).any(1)
    normal = df.is_anomaly.values == 0
    tr = (df.split.values == 'train') & normal & cut & ok
    va = (df.split.values == 'validation') & normal & cut & ok
    agree = (cut == (df.is_cutting.values == 1)).mean()
    print(f'veri: {len(df)} satir, egitim {tr.sum()}, dogrulama {va.sum()}, kesim tanimi etiketle uyum %{agree*100:.1f}', flush=True)

    mu = X[tr].mean(0); sd = X[tr].std(0); sd[sd < 1e-6] = 1.0
    Z = (X - mu) / sd
    m = make_ae(len(AE_FEATURES))
    cb = [tf.keras.callbacks.EarlyStopping(patience=6, restore_best_weights=True)]
    h = m.fit(Z[tr], Z[tr], validation_data=(Z[va], Z[va]), epochs=a.epochs, batch_size=256, verbose=0, callbacks=cb)
    print(f"AE: {len(h.history['loss'])} epoch, egitim kaybi {h.history['loss'][-1]:.4f}, dogrulama kaybi {min(h.history['val_loss']):.4f}", flush=True)

    # INT8 donusumu (ic katmanlar tam tamsayi, giris/cikis float)
    rep = Z[tr][np.random.choice(tr.sum(), 2000, replace=False)].astype(np.float32)
    conv = tf.lite.TFLiteConverter.from_keras_model(m)
    conv.optimizations = [tf.lite.Optimize.DEFAULT]
    conv.representative_dataset = lambda: ([r[None, :]] for r in rep)
    conv.target_spec.supported_ops = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]
    tfl = conv.convert()
    open(os.path.join(a.out, 'ae_int8.tflite'), 'wb').write(tfl)
    W = {f'w{i}': l.get_weights()[0] for i, l in enumerate(m.layers[1:])}
    W.update({f'b{i}': l.get_weights()[1] for i, l in enumerate(m.layers[1:])})
    np.savez(os.path.join(a.out, 'ae_float.npz'), **W)
    json.dump(dict(features=AE_FEATURES, mean=mu.tolist(), std=sd.tolist()), open(os.path.join(a.out, 'scaler.json'), 'w'), indent=1)

    # isil model: beklenen (sicaklik - ortam) = f(guc gecmisi)
    temp_ok = (df.split.values == 'train') & normal & df.spindle_temp_c.notna().values
    y = (df.spindle_temp_c - df.ambient_temp_c).values
    A = np.c_[TH, np.ones(len(TH))]
    lam = 1e-3
    coef = np.linalg.solve(A[temp_ok].T @ A[temp_ok] + lam * np.eye(A.shape[1]), A[temp_ok].T @ y[temp_ok])
    res = y - A @ coef
    vt = (df.split.values == 'validation') & normal
    print(f'isil model: egitim artik std {res[temp_ok].std():.2f} C, dogrulama artik std {res[vt].std():.2f} C', flush=True)
    json.dump(dict(features=THERMAL_FEATURES, coef=coef.tolist(), resid_std_train=float(res[temp_ok].std())),
              open(os.path.join(a.out, 'thermal.json'), 'w'), indent=1)

    # taban degerler: program + G-code satiri bazli normal kesim yuku; rulman bandi
    d = df[tr][['program_id', 'gcode_line', 'spindle_load_pct', 'spindle_rpm', 'vib_band_1500_3200_g']].copy()
    line_med = d.groupby(['program_id', 'gcode_line']).spindle_load_pct.median()
    prog_med = d.groupby('program_id').spindle_load_pct.median()
    line_tab = {}
    for (p, ln), v in line_med.items():
        line_tab.setdefault(p, {})[str(int(ln))] = round(float(v), 3)
    d['rpm_k'] = (d.spindle_rpm / 1000).round()
    bear = d.groupby('rpm_k').vib_band_1500_3200_g.median()
    json.dump(dict(line_load_median=line_tab, program_load_median={k: round(float(v), 3) for k, v in prog_med.items()},
                   bearing_band_median_by_rpm_k={str(int(k)): float(v) for k, v in bear.items()}),
              open(os.path.join(a.out, 'baselines.json'), 'w'), indent=1)

    # INT8 ile float ayni sonucu veriyor mu?
    try:
        from ai_edge_litert.interpreter import Interpreter
    except ImportError:
        Interpreter = tf.lite.Interpreter
    it = Interpreter(model_content=tfl); it.allocate_tensors()
    ii, oo = it.get_input_details()[0]['index'], it.get_output_details()[0]['index']
    sample = Z[va][:3000].astype(np.float32)
    e_f = ((m.predict(sample, verbose=0) - sample) ** 2).mean(1)
    e_q = []
    tq = time.perf_counter()
    for r in sample:
        it.set_tensor(ii, r[None, :]); it.invoke(); e_q.append(((it.get_tensor(oo)[0] - r) ** 2).mean())
    tq = (time.perf_counter() - tq) / len(sample) * 1e6
    corr = float(np.corrcoef(e_f, e_q)[0, 1])
    rep_ = dict(rows=int(len(df)), train_rows=int(tr.sum()), val_rows=int(va.sum()), cut_label_agreement=float(agree),
                epochs=len(h.history['loss']), val_loss=float(min(h.history['val_loss'])), tflite_bytes=len(tfl),
                params=int(m.count_params()), int8_vs_float_score_corr=corr, int8_invoke_us_pc=round(tq, 1),
                thermal_resid_std=float(res[temp_ok].std()), seconds=round(time.time() - t0, 1))
    json.dump(rep_, open(os.path.join(a.out, 'train_report.json'), 'w'), indent=1)
    print(json.dumps(rep_, indent=1))


if __name__ == '__main__':
    main()
