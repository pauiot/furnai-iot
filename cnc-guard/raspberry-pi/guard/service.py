#!/usr/bin/env python3
"""CNC-Guard canli cikarim servisi (Raspberry Pi 5).

MQTT'den kontrolcu + sensor + olay mesajlarini dinler, ayni saniyeye ait
mesajlari eslestirir, dedektoru calistirir ve sonuclari yayinlar:

  <prefix>/ml      her saniye: skor, saglik gostergeleri, seviye (dijital ikiz icin)
  <prefix>/alarms  alarm basladi / bitti olaylari (aciklamali)

Sonuclar ayrica results/ml_results.sqlite dosyasina yazilir (ts_ms ortak anahtar).

  python3 -m guard.service --models models
"""
import argparse, json, os, signal, sqlite3, sys, threading, time
from collections import OrderedDict

import paho.mqtt.client as mqtt

from .detector import Detector


def open_db(path):
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    con = sqlite3.connect(path, check_same_thread=False)
    con.execute('PRAGMA journal_mode=WAL')
    con.execute('PRAGMA synchronous=NORMAL')
    con.execute("""CREATE TABLE IF NOT EXISTS ml_results (ts_ms INTEGER PRIMARY KEY, ts_utc TEXT, job_id TEXT, program_id TEXT, state TEXT,
                   in_cut INTEGER, ae_score REAL, ae_score_ema REAL, temp_resid_c REAL, tool_load_ratio REAL, bearing_ratio REAL,
                   level INTEGER, alarms TEXT, flags TEXT, proc_us REAL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS alarm_log (id INTEGER PRIMARY KEY AUTOINCREMENT, ts_ms INTEGER, ts_utc TEXT, change TEXT,
                   alarm TEXT, level TEXT, job_id TEXT, details TEXT)""")
    return con


def main():
    ap = argparse.ArgumentParser(description='CNC-Guard canli cikarim servisi')
    ap.add_argument('--host', default='localhost')
    ap.add_argument('--port', type=int, default=1883)
    ap.add_argument('--prefix', default='atolye/cnc01')
    ap.add_argument('--models', default='models')
    ap.add_argument('--backend', default='auto', help='auto | litert | numpy')
    ap.add_argument('--results', default='results/ml_results.sqlite')
    a = ap.parse_args()

    det = Detector(a.models, a.backend)
    db = open_db(a.results)
    print(f'model: {det.ae.backend} | esikler: {"var" if det.thr else "YOK"} | sonuc dosyasi: {a.results}', flush=True)

    buf = OrderedDict()       # ts_ms -> {'c':..., 's':...}
    newest = {'ts': 0}
    lock = threading.Lock()
    stats = {'n': 0, 'us': 0.0, 'last_print': time.monotonic(), 'last': None}
    cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='cnc-guard-ml')

    def process(ts, item):
        t0 = time.perf_counter()
        r = det.step(item.get('c') or {'ts_ms': ts}, item.get('s'))
        us = (time.perf_counter() - t0) * 1e6
        stats['n'] += 1; stats['us'] += us; stats['last'] = r
        names = [x['tip'] for x in r.get('alarms', [])]
        msg = dict(ts_ms=r['ts_ms'], ts_utc=r['ts_utc'], job_id=r['job_id'], program_id=r['program_id'], state=r['state'], in_cut=r['in_cut'],
                   ae_score_ema=r['ae_score_ema'], temp_resid_c=r['temp_resid_c'], tool_load_ratio=r['tool_load_ratio'],
                   bearing_ratio=r['bearing_ratio'], level=r['level'], level_name=Detector.LEVELS[r['level']], alarms=names,
                   top_features=r['ae_top'] if r['level'] >= 2 else None, proc_us=round(us, 1))
        cli.publish(f'{a.prefix}/ml', json.dumps(msg, ensure_ascii=False))
        db.execute('INSERT OR REPLACE INTO ml_results VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   (r['ts_ms'], r['ts_utc'], r['job_id'], r['program_id'], r['state'], int(r['in_cut']), r['ae_score'], r['ae_score_ema'],
                    r['temp_resid_c'], r['tool_load_ratio'], r['bearing_ratio'], r['level'], ','.join(names), ','.join(r['flags']), round(us, 1)))
        for change, key in (('BASLADI', 'alarm_started'), ('BITTI', 'alarm_ended')):
            for n in r.get(key, []):
                info = next((x for x in r['alarms'] if x['tip'] == n), {})
                ev = dict(ts_ms=r['ts_ms'], ts_utc=r['ts_utc'], degisim=change, alarm=n, seviye=info.get('seviye'), job_id=r['job_id'],
                          program_id=r['program_id'], bilgi=info.get('bilgi'))
                cli.publish(f'{a.prefix}/alarms', json.dumps(ev, ensure_ascii=False, default=str), qos=1)
                db.execute('INSERT INTO alarm_log (ts_ms, ts_utc, change, alarm, level, job_id, details) VALUES (?,?,?,?,?,?,?)',
                           (r['ts_ms'], r['ts_utc'], change, n, info.get('seviye'), r['job_id'], json.dumps(info.get('bilgi'), ensure_ascii=False, default=str)))

    def drain(force=False):
        done = []
        for ts, item in buf.items():
            if ('c' in item and 's' in item) or force or newest['ts'] - ts > 3000:
                process(ts, item); done.append(ts)
            else:
                break   # zaman sirasini koru
        for ts in done:
            del buf[ts]

    def on_message(c, u, m):
        kind = m.topic.rsplit('/', 1)[-1]
        try:
            d = json.loads(m.payload)
        except ValueError:
            return
        with lock:
            if kind == 'events':
                det.on_event(d)
                return
            if kind == 'replay' and d.get('status') == 'started':
                # yeni senaryo: dedektor sifirdan baslar, ayni zaman araliginin eski alarm kayitlari silinir
                buf.clear(); newest['ts'] = 0; det.__init__(a.models, a.backend)
                db.execute('DELETE FROM alarm_log WHERE ts_ms >= ? AND ts_ms < ?', (d['start_ms'], d['end_ms']))
                return
            if kind == 'replay' and d.get('status') in ('finished', 'stopped'):
                drain(force=True)
                db.commit()
                print('REPLAY BITTI: tum veri islendi ve kaydedildi. Yeni replay bekleniyor (cikmak icin Ctrl+C).', flush=True)
                return
            if kind not in ('controller', 'sensors'):
                return
            ts = int(d['ts_ms'])
            if ts < newest['ts'] - 60_000:   # replay basa sardi: dedektoru sifirla
                buf.clear(); det.__init__(a.models, a.backend)
            item = buf.setdefault(ts, {})
            item['c' if kind == 'controller' else 's'] = d
            newest['ts'] = max(newest['ts'], ts)
            drain()
            if time.monotonic() - stats['last_print'] > 10 and stats['n']:
                r = stats['last']
                print(f"[{r['ts_utc']}] {stats['n']} adim, ort {stats['us'] / stats['n']:.0f} us | durum={r['state']} kesim={r['in_cut']} "
                      f"skor={r['ae_score_ema']} seviye={Detector.LEVELS[r['level']]} alarmlar={[x['tip'] for x in r['alarms']]}", flush=True)
                stats.update(n=0, us=0.0, last_print=time.monotonic())

    def on_connect(c, u, flags, rc, props=None):
        for t in ('controller', 'sensors', 'events', 'replay'):
            c.subscribe(f'{a.prefix}/{t}', qos=1)
        print('MQTT baglandi, dinleniyor...', flush=True)

    cli.on_message = on_message
    cli.on_connect = on_connect
    cli.connect(a.host, a.port, keepalive=30)
    stop = threading.Event()

    def on_signal(*_):
        if stop.is_set():      # ikinci Ctrl+C: beklemeden cik
            os._exit(1)
        stop.set()
        os.write(1, b'\nDurduruluyor... (hemen cikmak icin bir kez daha Ctrl+C)\n')

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    cli.loop_start()
    while not stop.wait(2.0):      # diske 2 saniyede bir toplu yaz (SD kart yavas)
        with lock:
            db.commit()
    cli.loop_stop()
    with lock:
        drain(force=True)
        db.commit()
    db.close()
    print('servis durdu', flush=True)


if __name__ == '__main__':
    main()
