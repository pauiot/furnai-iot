#!/usr/bin/env python3
"""CNC-Guard replay servisi.

SQLite veri setindeki kontrolcu ve sensor satirlarini zaman sirasiyla MQTT'ye basar.
Pi'deki cikarim servisi bu mesajlari gercek bir makineden geliyormus gibi dinler.
Gercek sensorler takildiginda yalnizca bu servis devre disi kalir.

Konular (topic):
  <prefix>/controller  -> Mach3 kontrolcu verisi (1 Hz)
  <prefix>/sensors     -> Pi sensor dugumu verisi (1 Hz)
  <prefix>/events      -> makine olaylari (JOB_START, PAUSE_M00, ESTOP ...)
  <prefix>/replay      -> replay durum mesajlari (basladi, bitti, ilerleme, duraklatildi, hiz)
Dinlenen konu:
  <prefix>/control     -> {"cmd":"pause"} | {"cmd":"resume"} | {"cmd":"speed","value":10} | {"cmd":"jump","ts_ms":...}
                          jump: veriyi atlamaz, hedefe kadar beklemeden akitir (dedektorun gecmisi bozulmaz)

Etiketler (labels tablosu) bilerek YAYINLANMAZ: modelin cevabi gormemesi gerekir.

Ornek:
  python3 replay.py --db ../data/cnc_digital_twin.sqlite --start 2026-11-24 --end 2026-11-27 --speed 60
"""
import argparse, json, signal, sqlite3, sys, threading, time
from collections import deque
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

CTRL_COLS = ['ts_utc', 'ts_ms', 'node_id', 'seq', 'source', 'job_id', 'program_id', 'state', 'gcode_line', 'work_x', 'work_y', 'work_z',
             'mach_x', 'mach_y', 'mach_z', 'vel_x_mm_min', 'vel_y_mm_min', 'vel_z_mm_min', 'vel_cv_mm_min', 'feed_cmd_mm_min',
             'feed_override_pct', 'spindle_cmd_rpm', 'is_moving', 'estop']
SENS_COLS = ['ts_utc', 'ts_ms', 'node_id', 'seq', 'boot_id', 'source', 'spindle_rpm', 'spindle_power_kw', 'spindle_load_pct',
             'spindle_current_a', 'spindle_temp_c', 'ambient_temp_c', 'vacuum_kpa', 'machine_power_kw', 'energy_kwh', 'vib_rms_g',
             'vib_peak_g', 'vib_crest', 'vib_kurtosis', 'vib_band_10_250_g', 'vib_band_250_750_g', 'vib_band_750_1500_g',
             'vib_band_1500_3200_g', 'vib_centroid_hz', 'vib_dom_freq_hz', 'vib_1x_g', 'sensor_status']
EV_COLS = ['ts_utc', 'ts_ms', 'node_id', 'event_type', 'job_id', 'details']


def to_ms(s):
    """'2026-11-24' veya '2026-11-24T08:00' (UTC) -> epoch ms"""
    if s is None:
        return None
    dt = datetime.fromisoformat(s.replace('Z', ''))
    return int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000)


def stream(con, t0, t1):
    """Uc tabloyu ts_ms sirasina gore birlestirilmis tek akis olarak dondurur."""
    q = []
    where = ' WHERE ts_ms >= ? AND ts_ms < ? ORDER BY ts_ms'
    args = (t0, t1)
    q.append(('controller', CTRL_COLS, con.execute(f"SELECT {','.join(CTRL_COLS)} FROM controller_telemetry" + where, args)))
    q.append(('sensors', SENS_COLS, con.execute(f"SELECT {','.join(SENS_COLS)} FROM sensor_telemetry" + where, args)))
    q.append(('events', EV_COLS, con.execute(f"SELECT {','.join(EV_COLS)} FROM machine_events" + where, args)))
    heads = []
    for name, cols, cur in q:
        row = cur.fetchone()
        heads.append([name, cols, cur, row])
    order = {'events': 0, 'controller': 1, 'sensors': 2}
    while True:
        live = [h for h in heads if h[3] is not None]
        if not live:
            return
        h = min(live, key=lambda h: (h[3][1], order[h[0]]))
        msg = dict(zip(h[1], h[3]))
        if h[0] == 'events' and msg.get('details'):
            msg['details'] = json.loads(msg['details'])
        yield h[0], msg
        h[3] = h[2].fetchone()


def main():
    ap = argparse.ArgumentParser(description='CNC-Guard replay servisi')
    ap.add_argument('--db', default='../data/cnc_digital_twin.sqlite')
    ap.add_argument('--host', default='localhost')
    ap.add_argument('--port', type=int, default=1883)
    ap.add_argument('--prefix', default='atolye/cnc01')
    ap.add_argument('--start', default=None, help='UTC baslangic, ornek 2026-11-24T05:00 (varsayilan: veri basi)')
    ap.add_argument('--end', default=None, help='UTC bitis (haric)')
    ap.add_argument('--speed', type=float, default=1.0, help='1 = gercek zaman, 60 = 60 kat hizli, 0 = beklemeden')
    ap.add_argument('--max-gap', type=float, default=5.0, help='veride bundan uzun bosluklar (gece, mola) bu kadar saniyeye kisaltilir (duvar saati)')
    ap.add_argument('--loop', action='store_true', help='bitince basa don')
    ap.add_argument('--dry-run', action='store_true', help='MQTT yerine ekrana yaz')
    a = ap.parse_args()

    con = sqlite3.connect(f'file:{a.db}?mode=ro', uri=True)
    lo, hi = con.execute('SELECT MIN(ts_ms), MAX(ts_ms) FROM controller_telemetry').fetchone()
    t0 = to_ms(a.start) or lo
    t1 = to_ms(a.end) or hi + 1

    ctl = dict(speed=a.speed, paused=False, jump=0, dirty=False)
    inflight, seen = deque(), dict(ml=0.0)   # dedektorun henuz islemedigi saniyeler (geride kalirsa yavaslariz)

    def on_message(m):
        try:
            d = json.loads(m.payload)
            if m.topic.endswith('/ml'):
                seen['ml'] = time.monotonic()
                while inflight and inflight[0] <= d['ts_ms']:
                    inflight.popleft()
                return
            cmd = d.get('cmd')
            if cmd in ('pause', 'resume'):
                ctl['paused'] = cmd == 'pause'
            elif cmd == 'speed':
                ctl['speed'] = min(1000.0, max(0.1, float(d['value'])))
            elif cmd == 'jump':
                ctl.update(jump=int(d['ts_ms']), paused=False)
            ctl['dirty'] = True
        except (ValueError, KeyError, TypeError, IndexError):
            pass

    cli = None
    if not a.dry_run:
        cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='cnc-guard-replay')
        cli.on_connect = lambda c, *_: c.subscribe([(f'{a.prefix}/control', 1), (f'{a.prefix}/ml', 0)])
        cli.on_message = lambda c, u, m: on_message(m)
        cli.connect(a.host, a.port, keepalive=30)
        cli.loop_start()

    stop = {'flag': False}
    signal.signal(signal.SIGINT, lambda *_: stop.update(flag=True))
    signal.signal(signal.SIGTERM, lambda *_: stop.update(flag=True))

    def pub(topic, payload, qos=0):
        s = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
        if cli:
            cli.publish(f'{a.prefix}/{topic}', s, qos=qos)
        else:
            print(f'{a.prefix}/{topic} {s[:160]}')

    def state(ts, n):
        ctl['dirty'] = False
        pub('replay', dict(status='progress', data_ts_ms=ts, messages=n, speed=ctl['speed'], paused=ctl['paused'], jumping=bool(ctl['jump'])), qos=1)

    def wait(prev, ts, n):
        """Sonraki saniyenin zamani gelene kadar bekler. Hiz ve duraklatma hemen etki eder."""
        if ctl['jump'] and ts >= ctl['jump']:
            ctl.update(jump=0, dirty=True)
        left = 0.0 if prev is None else (ts - prev) / 1000.0     # kalan veri suresi (s)
        last = time.monotonic()
        while not stop['flag']:
            if ctl['dirty']:
                state(ts, n)
            now = time.monotonic()
            if ctl['paused']:
                time.sleep(0.05); last = time.monotonic(); clock['debt'] = 0.0
                continue
            if len(inflight) > 300:                              # dedektor geride: yetismesini bekle
                if now - max(seen['ml'], last) > 1.5:
                    inflight.clear()                             # dedektor calismiyor, beklemeden devam
                time.sleep(0.002)
                continue
            sp = ctl['speed']
            if ctl['jump'] or sp <= 0:
                return
            need = min(left / sp, a.max_gap) - clock['debt']      # uzun bosluklari kisalt, uyku hatasini telafi et
            step = min(need, 0.05)
            if step > 0:
                time.sleep(step)
            dt = time.monotonic() - now
            if need - dt <= 0:
                clock['debt'] = min(0.5, dt - need)
                return
            left = min(left, a.max_gap * sp) - (dt + clock['debt']) * sp
            clock['debt'] = 0.0

    clock = dict(debt=0.0)
    while not stop['flag']:
        pub('replay', dict(status='started', start_ms=t0, end_ms=t1, speed=a.speed, wall_ms=int(time.time() * 1000)), qos=1)
        n = 0
        prev_ts = None
        last_report = time.monotonic()
        for topic, msg in stream(con, t0, t1):
            if stop['flag']:
                break
            new_second = prev_ts is None or msg['ts_ms'] > prev_ts
            if new_second:
                wait(prev_ts, msg['ts_ms'], n)
                if stop['flag']:
                    break
                prev_ts = msg['ts_ms']
                if cli:
                    inflight.append(prev_ts)
            msg['replay_wall_ms'] = int(time.time() * 1000)
            pub(topic, msg, qos=1 if topic == 'events' else 0)
            n += 1
            if time.monotonic() - last_report > 10:
                state(msg['ts_ms'], n)
                last_report = time.monotonic()
        pub('replay', dict(status='finished' if not stop['flag'] else 'stopped', messages=n), qos=1)
        print(f'replay bitti: {n} mesaj', file=sys.stderr)
        if not a.loop:
            break
    if cli:
        time.sleep(0.5)
        cli.loop_stop()
        cli.disconnect()


if __name__ == '__main__':
    main()
