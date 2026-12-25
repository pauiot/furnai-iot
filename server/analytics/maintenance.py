"""Makine bakım kuralları — günde birkaç kez çalışır, `maintenance_alerts` açar/kapatır.

Kurallar bilerek basit ve açıklanabilirdir; her uyarı kanıtını (`evidence`) taşır. Eşikler makineye göre
`machines.maintenance_plan` içinden ezilebilir. ISO 20816 sınırları makine sınıfına bağlıdır; buradaki varsayılanlar
küçük makineler için başlangıç değeridir, sahada doğrulanmalıdır.
"""
from __future__ import annotations

import json
import os

import psycopg
from psycopg.rows import dict_row

DEFAULTS = {
    "reference_rpm": 18000,
    "vib_warn_mm_s": 2.8, "vib_alarm_mm_s": 4.5, "vib_growth": 1.5,
    "hf_growth": 2.0,
    "idle_power_growth": 1.15,
    "vfd_delta_t_growth_c": 8.0,
    "spindle_temp_alarm_c": 60.0,
    "lubrication_cut_hours": 40.0,
    "alarm_rate_growth": 3.0,
}


def daily_median(cursor, machine: str, column: str, rpm: float, days: int = 60) -> list[tuple]:
    cursor.execute(
        f"SELECT time_bucket('1 day', time) AS day, percentile_cont(0.5) WITHIN GROUP (ORDER BY {column}) AS value "
        f"FROM telemetry WHERE machine_id = %s AND state = 'SPINDLE_IDLE' AND {column} IS NOT NULL "
        f"AND spindle_rpm BETWEEN %s AND %s AND time > now() - make_interval(days => %s) GROUP BY day ORDER BY day",
        (machine, rpm - 500, rpm + 500, days))
    return [(row["day"], row["value"]) for row in cursor.fetchall()]


def baseline_vs_recent(series: list[tuple], base_days: int = 14, recent_days: int = 3):
    if len(series) < base_days + recent_days:
        return None
    base = sorted(value for _, value in series[:base_days])[base_days // 2]
    recent = sorted(value for _, value in series[-recent_days:])[recent_days // 2]
    return base, recent


def evaluate(cursor, machine: dict) -> list[dict]:
    plan = {**DEFAULTS, **(machine["maintenance_plan"] or {})}
    machine_id, findings = machine["id"], []

    vib = baseline_vs_recent(daily_median(cursor, machine_id, "vib_vrms_mm_s", plan["reference_rpm"]))
    if vib:
        base, recent = vib
        if recent >= plan["vib_alarm_mm_s"]:
            findings.append(("spindle_bearing", "vib_zone_d", "alarm", {"recent_mm_s": recent, "baseline_mm_s": base}))
        elif recent >= plan["vib_warn_mm_s"] or recent >= base * plan["vib_growth"]:
            findings.append(("spindle_bearing", "vib_growth", "warning", {"recent_mm_s": recent, "baseline_mm_s": base}))

    hf = baseline_vs_recent(daily_median(cursor, machine_id, "vib_hf_g", plan["reference_rpm"]))
    if hf and hf[0] > 0 and hf[1] >= hf[0] * plan["hf_growth"]:
        findings.append(("spindle_bearing", "hf_band_growth", "warning", {"recent_g": hf[1], "baseline_g": hf[0]}))

    # Rölanti gücü: aynı devirde zamanla artış → sürtünme (rulman, yağlama, pens/somun dengesizliği).
    cursor.execute(
        "SELECT rpm_bucket, (array_agg(watts ORDER BY time))[1:24] AS first, (array_agg(watts ORDER BY time DESC))[1:24] AS last "
        "FROM idle_power WHERE machine_id = %s AND time > now() - interval '90 days' GROUP BY rpm_bucket HAVING count(*) > 96",
        (machine_id,))
    for row in cursor.fetchall():
        first, last = sorted(row["first"]), sorted(row["last"])
        base, recent = first[len(first) // 2], last[len(last) // 2]
        if base > 0 and recent >= base * plan["idle_power_growth"]:
            findings.append(("spindle", f"idle_power_{row['rpm_bucket']}", "warning",
                             {"rpm_bucket": row["rpm_bucket"], "baseline_w": base, "recent_w": recent}))

    # Sürücü soğutması: kesim sırasında (soğutucu − ortam) farkının artması → fan/filtre tozlanması.
    cursor.execute(
        "SELECT time_bucket('1 day', time) AS day, max(vfd_temp_c - temp_ambient_c) AS delta FROM telemetry "
        "WHERE machine_id = %s AND state = 'CUTTING' AND vfd_temp_c IS NOT NULL AND temp_ambient_c IS NOT NULL "
        "AND time > now() - interval '60 days' GROUP BY day ORDER BY day", (machine_id,))
    delta = baseline_vs_recent([(row["day"], row["delta"]) for row in cursor.fetchall()])
    if delta and delta[1] - delta[0] >= plan["vfd_delta_t_growth_c"]:
        findings.append(("vfd_cooling", "delta_t_growth", "warning", {"baseline_c": delta[0], "recent_c": delta[1]}))

    cursor.execute("SELECT max(temp_spindle_c) AS t FROM telemetry WHERE machine_id = %s AND time > now() - interval '1 day'",
                   (machine_id,))
    hottest = cursor.fetchone()["t"]
    if hottest is not None and hottest >= plan["spindle_temp_alarm_c"]:
        findings.append(("spindle", "over_temperature", "alarm", {"max_c": hottest}))

    # Planlı yağlama: son yağlamadan bu yana KESİM saati (açık kalma değil).
    cursor.execute(
        "SELECT coalesce(sum(cutting_s), 0) / 3600.0 AS hours FROM telemetry_1m WHERE machine_id = %s AND bucket > "
        "coalesce((SELECT max(done_at) FROM maintenance_log WHERE machine_id = %s AND component = 'lubrication'), "
        "'-infinity'::timestamptz)", (machine_id, machine_id))
    hours = float(cursor.fetchone()["hours"])
    if hours >= plan["lubrication_cut_hours"]:
        findings.append(("lubrication", "cut_hours", "info", {"cut_hours_since": round(hours, 1)}))

    cursor.execute(
        "SELECT count(*) FILTER (WHERE time > now() - interval '7 days') AS last_week, "
        "count(*) FILTER (WHERE time <= now() - interval '7 days') / 4.0 AS weekly_avg FROM events "
        "WHERE machine_id = %s AND kind = 'alarm' AND time > now() - interval '35 days'", (machine_id,))
    alarms = cursor.fetchone()
    if alarms["last_week"] >= 3 and alarms["last_week"] >= plan["alarm_rate_growth"] * max(float(alarms["weekly_avg"]), 1.0):
        findings.append(("controller", "alarm_rate", "warning", {"last_week": alarms["last_week"],
                                                                "weekly_avg": float(alarms["weekly_avg"])}))
    return [{"component": c, "rule": r, "severity": s, "evidence": e} for c, r, s, e in findings]


def main() -> None:
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT id, maintenance_plan FROM machines WHERE kind <> 'vision_station'")
        for machine in cursor.fetchall():
            findings = evaluate(cursor, machine)
            for finding in findings:
                cursor.execute(
                    "INSERT INTO maintenance_alerts (machine_id, component, rule, severity, evidence) VALUES (%s,%s,%s,%s,%s) "
                    "ON CONFLICT (machine_id, component, rule) WHERE closed_at IS NULL "
                    "DO UPDATE SET severity = EXCLUDED.severity, evidence = EXCLUDED.evidence",
                    (machine["id"], finding["component"], finding["rule"], finding["severity"],
                     json.dumps(finding["evidence"], default=str)))
            active = [(item["component"], item["rule"]) for item in findings]
            cursor.execute("SELECT id, component, rule FROM maintenance_alerts WHERE machine_id = %s AND closed_at IS NULL",
                           (machine["id"],))
            for alert in cursor.fetchall():
                if (alert["component"], alert["rule"]) not in active:
                    cursor.execute("UPDATE maintenance_alerts SET closed_at = now() WHERE id = %s", (alert["id"],))
        connection.commit()


if __name__ == "__main__":
    main()
