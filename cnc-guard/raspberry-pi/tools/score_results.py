#!/usr/bin/env python3
"""Pi'de uretilen ml_results.sqlite sonuclarini veri setindeki etiketlerle karsilastirir.

  python3 tools/score_results.py --results results/ml_results.sqlite --db data/cnc_digital_twin.sqlite
"""
import argparse, sqlite3


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--results', default='results/ml_results.sqlite')
    ap.add_argument('--db', default='data/cnc_digital_twin.sqlite')
    a = ap.parse_args()
    con = sqlite3.connect(a.results)
    con.execute('ATTACH DATABASE ? AS ds', (a.db,))
    lo, hi, n, us = con.execute('SELECT MIN(ts_ms), MAX(ts_ms), COUNT(*), AVG(proc_us) FROM ml_results').fetchone()
    print(f'{n} saniye islendi, ortalama islem suresi {us:.0f} us')
    print('\nEtiketli anomali olaylari ve ilk ilgili alarm:')
    q = """SELECT e.event_id, e.anomaly_type, e.start_utc, e.start_ms, e.end_ms,
                  (SELECT MIN(r.ts_ms) FROM ml_results r WHERE r.ts_ms BETWEEN e.start_ms AND e.end_ms + 120000 AND r.level >= 1 AND r.alarms <> '') AS first_alarm
           FROM ds.anomaly_events e WHERE e.start_ms BETWEEN ? AND ? ORDER BY e.start_ms"""
    for eid, typ, st, s_ms, e_ms, fa in con.execute(q, (lo, hi)):
        print(f"  {eid:3d} {typ:30s} {st}  ->  {'YAKALANDI, gecikme ' + str(round((fa - s_ms) / 1000)) + ' s' if fa else 'YAKALANMADI'}")
    print('\nAlarm baslangiclari (uyari/kritik), etiket durumuna gore:')
    q = """SELECT a.alarm, SUM(CASE WHEN l.is_anomaly = 1 THEN 1 ELSE 0 END), SUM(CASE WHEN l.is_anomaly = 0 THEN 1 ELSE 0 END)
           FROM alarm_log a LEFT JOIN ds.labels l ON l.ts_ms = a.ts_ms WHERE a.change = 'BASLADI' AND a.level IN ('uyari', 'kritik') GROUP BY a.alarm"""
    for name, an, no in con.execute(q):
        print(f'  {name:38s} anomali sirasinda: {an:4d}   normal sirasinda: {no:4d}')


if __name__ == '__main__':
    main()
