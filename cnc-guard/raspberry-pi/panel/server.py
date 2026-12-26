#!/usr/bin/env python3
"""CNC-Guard dijital ikiz paneli.

MQTT'deki makine, sensor ve dedektor mesajlarini dinler, tarayiciya canli aktarir (SSE).
Ek paket ve internet gerektirmez.

  .venv/bin/python panel/server.py        ->  http://<pi-adresi>:8080
"""
import argparse, json, os, signal, sqlite3, subprocess, sys, threading, time
from collections import OrderedDict, deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import paho.mqtt.client as mqtt

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# Zamanlar UTC (atolye saati = UTC + 3)
SCENARIOS = OrderedDict([
    ('normal', dict(ad='Normal üretim', start='2026-11-16T07:00', end='2026-11-16T07:30', speed=10,
                    aciklama='16 Kasım, sağlıklı makine. Alarm beklenmez.')),
    ('kirik', dict(ad='Takım kırılması', start='2026-11-24T11:13:30', end='2026-11-24T11:18', speed=3, olay='tool_breakage', once=15, alarm=['KESIM_YUKU_YOK_TAKIM_KIRIK_SUPHESI', 'ANORMAL_CALISMA'],
                   aciklama='24 Kasım 14:15. Kesim sürerken yük aniden kaybolur.')),
    ('vakum', dict(ad='Vakum arızası', start='2026-11-25T08:11:30', end='2026-11-25T08:17', speed=3, olay='vacuum_loss_trip', once=15, alarm=['VAKUM_DUSUK'],
                   aciklama='25 Kasım 11:14. Pompa durur, operatör acil stop yapar. O gün rulman da bozulmaktadır.')),
    ('rulman', dict(ad='Rulman bozulması', start='2026-11-25T05:00', end='2026-11-25T14:10', speed=100, olay='spindle_bearing_degradation', once=300, erken=True, alarm=['ANORMAL_CALISMA', 'RULMAN_BOZULMASI_OLASI'],
                    aciklama='25 Kasım, tüm iş günü. Bozulma yavaş yavaş ilerler, uyarı etiketten saatler önce gelir.')),
    ('fan', dict(ad='Soğutma fanı arızası', start='2026-11-23T05:00', end='2026-11-23T14:10', speed=100, olay='spindle_cooling_fan_failure', once=300, alarm=['SPINDLE_SOGUTMA_SORUNU'],
                 aciklama='23 Kasım, tüm iş günü. Fan 14:30\'da durur, sıcaklık yavaşça beklentiden ayrılır.')),
    ('gercek', dict(ad='Gerçek makine kaydı', start='2026-11-28T14:15:45', end='2026-11-28T14:21:40', speed=3,
                    aciklama='28 Kasım, atölyedeki Mach3\'ten alınan gerçek hareket. Sensör sinyalleri sentetiktir.')),
])
# yeni turde ilk kez gorulunce akisi duraklatan alarmlar (sensor uyarilari haric)
PAUSE_ON = {'ANORMAL_CALISMA', 'KESIM_YUKU_YOK_TAKIM_KIRIK_SUPHESI', 'VAKUM_DUSUK', 'SPINDLE_SOGUTMA_SORUNU', 'RULMAN_BOZULMASI_OLASI', 'TAKIM_ASINMASI_OLASI'}


def load_marks(db):
    """Senaryolarin zaman araligi ve etiketli arizalari. Yalnizca ekranda karsilastirma icindir; dedektor bunlari gormez."""
    con = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    ms = lambda s: int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp() * 1000)
    for s in SCENARIOS.values():
        s['t0'], s['t1'] = ms(s['start']), ms(s['end'])
        ev = con.execute('SELECT start_ms FROM anomaly_events WHERE anomaly_type=? AND start_ms BETWEEN ? AND ?', (s.get('olay'), s['t0'], s['t1'])).fetchone()
        s['ariza'] = ev[0] if ev else None
    con.close()


# istemciye giden nokta: sutun sirasi
COLS = ['ts', 'x', 'y', 'z', 'load', 'vib', 'temp', 'vac', 'score', 'cut', 'level']


class Hub:
    """Son durum + grafik gecmisi. Tum erisim lock altinda."""

    def __init__(self):
        self.lock = threading.Condition()
        self.epoch = 0            # her yeni senaryoda artar; tarayici ekrani temizler
        self.pending = OrderedDict()
        self.points = []
        self.latest = {}
        self.alarms = deque(maxlen=200)
        self.alarm_n = 0
        self.replay = {'status': 'idle'}
        self.scenario = None
        self.ml_wall = 0.0
        self.data_wall = 0.0
        self.mqtt_ok = False
        self.auto_pause = True
        self.seen, self.paused_by, self.jump_ts = set(), None, 0
        self.send = lambda d: None      # replay'e komut gonderir
        self.first = {}                 # alarm tipi -> ilk baslangic (ts_ms)

    def reset(self):
        self.epoch += 1
        self.pending.clear(); self.points = []; self.latest = {}
        self.alarms.clear(); self.alarm_n = 0
        self.seen, self.paused_by, self.jump_ts, self.first = set(), None, 0, {}

    def message(self, kind, d):
        now = time.monotonic()
        with self.lock:
            if kind == 'replay':
                if d.get('status') == 'started':
                    self.reset(); self.replay = d
                else:
                    self.replay = {**self.replay, **d}
            elif kind == 'alarms':
                self.alarm_n += 1
                self.alarms.append({**d, 'n': self.alarm_n})
                name, ts = d.get('alarm'), d.get('ts_ms') or 0
                if d.get('degisim') == 'BASLADI':
                    self.first.setdefault(name, ts)
                    if name in PAUSE_ON and name not in self.seen and ts >= self.jump_ts:
                        self.seen.add(name)
                        if self.auto_pause:
                            self.paused_by = name
                            self.send({'cmd': 'pause'})
            elif kind == 'events':
                self.alarm_n += 1
                self.alarms.append(dict(n=self.alarm_n, ts_ms=d.get('ts_ms'), olay=d.get('event_type'), job_id=d.get('job_id')))
            elif kind in ('controller', 'sensors', 'ml'):
                ts = int(d['ts_ms'])
                self.data_wall = now
                if kind == 'ml':
                    self.ml_wall = now
                it = self.pending.setdefault(ts, {'w': now})
                it[kind] = d
                self.flush(now)

    def flush(self, now):
        """Dedektor sonucu gelen saniyeleri sirayla grafige ekler. Dedektor kapaliysa 3 s sonra onsuz ekler."""
        while self.pending:
            ts, it = next(iter(self.pending.items()))
            if 'ml' not in it and now - it['w'] < 3.0:
                break
            del self.pending[ts]
            c, s, m = it.get('controller') or {}, it.get('sensors') or {}, it.get('ml') or {}
            if not c and not s:
                continue
            self.latest = {'c': c, 's': s, 'm': m, 'ts': ts}
            self.points.append([ts, c.get('work_x'), c.get('work_y'), c.get('work_z'), s.get('spindle_load_pct'), s.get('vib_rms_g'),
                                s.get('spindle_temp_c'), s.get('vacuum_kpa'), m.get('ae_score_ema'), 1 if m.get('in_cut') else 0, m.get('level')])

    def snapshot(self, epoch, sent, alarm_sent):
        with self.lock:
            now = time.monotonic()
            self.flush(now)
            if epoch != self.epoch:
                sent, alarm_sent = 0, 0
            pts = self.points[sent:]
            n = sent + len(pts)
            if len(pts) > 6000:       # sonradan baglanan tarayici: gecmisi seyrelt
                k = len(pts) // 6000 + 1
                pts = pts[:-600:k] + pts[-600:]
            l = self.latest
            c, s, m = l.get('c', {}), l.get('s', {}), l.get('m', {})
            return dict(
                epoch=self.epoch, points=pts, alarms=[a for a in self.alarms if a['n'] > alarm_sent],
                now=dict(ts=l.get('ts'), state=c.get('state'), program=c.get('program_id'), job=c.get('job_id'), line=c.get('gcode_line'),
                         feed=c.get('vel_cv_mm_min'), rpm=s.get('spindle_rpm'), load=s.get('spindle_load_pct'), temp=s.get('spindle_temp_c'),
                         vac=s.get('vacuum_kpa'), vib=s.get('vib_rms_g'), source=c.get('source'),
                         tool=m.get('tool_load_ratio'), bearing=m.get('bearing_ratio'), resid=m.get('temp_resid_c'), score=m.get('ae_score_ema'),
                         cut=m.get('in_cut'), level=m.get('level'), active=m.get('alarms') or [], us=m.get('proc_us')),
                replay=self.replay, scenario=self.scenario, auto=self.auto_pause, paused_by=self.paused_by, first=self.first,
                health=dict(mqtt=self.mqtt_ok, data=now - self.data_wall < 8, detector=now - self.ml_wall < 8)), n, self.alarm_n


class Player:
    """replay.py surecini baslatir / durdurur. Yalnizca listedeki senaryolar calisir."""

    def __init__(self, a):
        self.a, self.p, self.lock = a, None, threading.Lock()

    def stop(self):
        if self.p and self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(5)
            except subprocess.TimeoutExpired:
                self.p.kill()
        self.p = None

    def start(self, key):
        s = SCENARIOS[key]
        with self.lock:
            self.stop()
            self.p = subprocess.Popen([sys.executable, os.path.join(ROOT, 'replay', 'replay.py'), '--db', self.a.db, '--host', self.a.mqtt_host,
                                       '--port', str(self.a.mqtt_port), '--prefix', self.a.prefix, '--start', s['start'], '--end', s['end'],
                                       '--speed', str(s['speed'])], stderr=subprocess.DEVNULL)


def program_path(db, program):
    """Programin tam takim yolu: tamamlanmis bir isin konumlari (arka plan cizimi icin)."""
    con = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    try:
        r = con.execute("SELECT job_id FROM jobs WHERE program_id=? AND status='completed' ORDER BY start_ms LIMIT 1", (program,)).fetchone()
        return [] if not r else [list(x) for x in con.execute('SELECT work_x, work_y, work_z FROM controller_telemetry WHERE job_id=? ORDER BY ts_ms', r)]
    finally:
        con.close()


def make_handler(hub, player, a):
    cache = {}

    class H(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *_):
            pass

        def reply(self, body, ctype='application/json; charset=utf-8', code=200, extra=()):
            b = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(b))); self.send_header('Cache-Control', 'no-store')
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            u = urlparse(self.path)
            if u.path == '/':
                self.reply(open(os.path.join(HERE, 'index.html'), 'rb').read(), 'text/html; charset=utf-8')
            elif u.path == '/api/config':
                self.reply(dict(cols=COLS, thresholds=json.load(open(os.path.join(a.models, 'thresholds.json'))),
                                model_bytes=os.path.getsize(os.path.join(a.models, 'ae_int8.tflite')),
                                scenarios=[dict(id=k, ad=v['ad'], aciklama=v['aciklama'], speed=v['speed'], t0=v['t0'], t1=v['t1'], ariza=v['ariza'],
                                                erken=v.get('erken', False), alarm=v.get('alarm', [])) for k, v in SCENARIOS.items()]))
            elif u.path == '/api/path':
                p = parse_qs(u.query).get('program', [''])[0]
                if p not in cache:
                    cache[p] = program_path(a.db, p)
                self.reply(cache[p])
            elif u.path == '/api/csv':
                with hub.lock:
                    pts = list(hub.points)
                txt = ','.join(COLS) + '\n' + '\n'.join(','.join('' if v is None else str(v) for v in p) for p in pts)
                self.reply(txt.encode(), 'text/csv; charset=utf-8', extra=[('Content-Disposition', 'attachment; filename="cnc_guard_kayit.csv"')])
            elif u.path == '/api/stream':
                self.stream()
            else:
                self.reply({'hata': 'bulunamadi'}, code=404)

        def do_POST(self):
            self.rfile.read(int(self.headers.get('Content-Length') or 0))
            u = urlparse(self.path)
            if u.path == '/api/start':
                k = parse_qs(u.query).get('id', [''])[0]
                if k not in SCENARIOS:
                    return self.reply({'hata': 'bilinmeyen senaryo'}, code=400)
                hub.scenario = k
                player.start(k)
                self.reply({'ok': True})
            elif u.path == '/api/control':
                g = parse_qs(u.query)
                cmd, v = g.get('cmd', [''])[0], g.get('value', [''])[0]
                sc = SCENARIOS.get(hub.scenario)
                if cmd in ('pause', 'resume'):
                    hub.paused_by = None
                    hub.send({'cmd': cmd})
                elif cmd == 'speed':
                    try:
                        hub.send({'cmd': 'speed', 'value': float(v)})
                    except ValueError:
                        return self.reply({'hata': 'gecersiz hiz'}, code=400)
                elif cmd == 'auto':
                    hub.auto_pause = v == '1'
                elif cmd == 'jump' and sc and sc['ariza']:
                    hub.paused_by, hub.jump_ts = None, sc['ariza'] - sc['once'] * 1000
                    hub.send({'cmd': 'jump', 'ts_ms': hub.jump_ts})
                else:
                    return self.reply({'hata': 'bilinmeyen komut'}, code=400)
                self.reply({'ok': True})
            else:
                self.reply({'hata': 'bulunamadi'}, code=404)

        def stream(self):
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream'); self.send_header('Cache-Control', 'no-store'); self.send_header('Connection', 'close')
            self.end_headers()
            self.close_connection = True
            epoch, sent, asent = -1, 0, 0
            try:
                while True:
                    snap, sent, asent = hub.snapshot(epoch, sent, asent)
                    epoch = snap['epoch']
                    self.wfile.write(b'data: ' + json.dumps(snap, ensure_ascii=False, separators=(',', ':')).encode() + b'\n\n')
                    self.wfile.flush()
                    time.sleep(0.2)
            except OSError:
                pass

    return H


def main():
    ap = argparse.ArgumentParser(description='CNC-Guard dijital ikiz paneli')
    ap.add_argument('--db', default=os.path.join(ROOT, 'data', 'cnc_digital_twin.sqlite'))
    ap.add_argument('--models', default=os.path.join(ROOT, 'models'))
    ap.add_argument('--mqtt-host', default='localhost')
    ap.add_argument('--mqtt-port', type=int, default=1883)
    ap.add_argument('--prefix', default='atolye/cnc01')
    ap.add_argument('--port', type=int, default=8080)
    a = ap.parse_args()

    load_marks(a.db)
    hub, player = Hub(), Player(a)
    cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='cnc-guard-panel')

    def on_connect(c, u, flags, rc, props=None):
        hub.mqtt_ok = True
        c.subscribe(f'{a.prefix}/#', qos=1)

    def on_message(c, u, m):
        try:
            hub.message(m.topic.rsplit('/', 1)[-1], json.loads(m.payload))
        except (ValueError, KeyError):
            pass

    hub.send = lambda d: cli.publish(f'{a.prefix}/control', json.dumps(d), qos=1)
    cli.on_connect, cli.on_message = on_connect, on_message
    cli.on_disconnect = lambda *_: setattr(hub, 'mqtt_ok', False)
    cli.connect(a.mqtt_host, a.mqtt_port, keepalive=30)
    cli.loop_start()

    srv = ThreadingHTTPServer(('0.0.0.0', a.port), make_handler(hub, player, a))
    srv.daemon_threads = True
    stop = lambda *_: threading.Thread(target=srv.shutdown, daemon=True).start()
    signal.signal(signal.SIGINT, stop); signal.signal(signal.SIGTERM, stop)
    print(f'panel hazir: port {a.port}', flush=True)
    srv.serve_forever()
    player.stop()
    print('panel durdu', flush=True)


if __name__ == '__main__':
    main()
