#!/usr/bin/env python3
"""MQTT akisini dogrulamak icin basit dinleyici.

Her 5 saniyede konu basina mesaj sayisini ve son degerleri yazar,
sensor dugumunde seq atlamalarini ve boot_id degisimlerini bildirir.

  python3 monitor.py --host localhost
"""
import argparse, json, time
from collections import Counter

import paho.mqtt.client as mqtt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', default='localhost')
    ap.add_argument('--port', type=int, default=1883)
    ap.add_argument('--prefix', default='atolye/cnc01')
    ap.add_argument('--every', type=float, default=5.0)
    a = ap.parse_args()

    cnt = Counter()
    last = {}
    node = {'seq': None, 'boot': None}

    def on_msg(c, u, m):
        topic = m.topic.split('/')[-1]
        cnt[topic] += 1
        try:
            d = json.loads(m.payload)
        except ValueError:
            return
        last[topic] = d
        if topic == 'events':
            print(f"  OLAY {d.get('ts_utc')} {d.get('event_type')} {d.get('job_id') or ''} {json.dumps(d.get('details'), ensure_ascii=False)}")
        if topic == 'sensors':
            if node['boot'] and d.get('boot_id') != node['boot']:
                print(f"  ! boot_id degisti: {node['boot']} -> {d.get('boot_id')} ({d.get('ts_utc')})")
            elif node['seq'] is not None and d.get('seq') != node['seq'] + 1:
                print(f"  ! seq atladi: {node['seq']} -> {d.get('seq')} ({d.get('ts_utc')})")
            node['seq'], node['boot'] = d.get('seq'), d.get('boot_id')
        if topic == 'replay':
            print(f"  REPLAY {d}")
            if d.get('status') in ('finished', 'stopped'):
                print('  >>> Replay bitti. Cikmak icin Ctrl+C.', flush=True)
        if topic == 'alarms':
            print(f"  ALARM {d.get('degisim')}: {d.get('alarm')} [{d.get('seviye')}] {d.get('ts_utc')} {d.get('job_id') or ''} {d.get('bilgi') if d.get('degisim') == 'BASLADI' else ''}")

    cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='cnc-guard-monitor')
    cli.on_message = on_msg
    cli.connect(a.host, a.port)
    cli.subscribe(f'{a.prefix}/#', qos=1)
    cli.loop_start()
    try:
        while True:
            time.sleep(a.every)
            c, s = last.get('controller', {}), last.get('sensors', {})
            print(f"[{s.get('ts_utc', '-')}] msj/{a.every:.0f}s: {dict(cnt)} | durum={c.get('state')} prog={c.get('program_id')} satir={c.get('gcode_line')} "
                  f"| yuk={s.get('spindle_load_pct')}% T={s.get('spindle_temp_c')}C vakum={s.get('vacuum_kpa')} vib_rms={s.get('vib_rms_g')}g", flush=True)
            m = last.get('ml')
            if m:
                print(f"      ML: seviye={m.get('level_name')} skor={m.get('ae_score_ema')} takim_orani={m.get('tool_load_ratio')} "
                      f"rulman_orani={m.get('bearing_ratio')} isil_artik={m.get('temp_resid_c')}C sure={m.get('proc_us')}us", flush=True)
            cnt.clear()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
