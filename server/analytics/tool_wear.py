"""Takım aşınma indeksi ve kalan ömür (RUL) — her 15 dakikada bir (cron/systemd timer).

Yöntem (açıklanabilir, az veriyle çalışır):
  1. Segmentler aynı koşul kovasına ayrılır: (malzeme, kalınlık, devir kovası). Farklı koşullardaki J/mm doğrudan
     karşılaştırılamaz.
  2. Kova başına referans = bu takım örneğinin o kovadaki ilk 5 segmentinin medyanı (taze takım). Kovada 5 segment
     yoksa filo referansı: aynı (takım tipi, Ø, malzeme, kalınlık) için bütün takım örneklerinin taze medyanı.
  3. aşınma oranı = J/mm ÷ referans → 5'li hareketli medyan → aşınma indeksi (1,0 = taze).
  4. Son 40 noktada aşınma ~ kümülatif kesim yolu için Theil–Sen eğimi (aykırı değere dayanıklı).
     RUL = (eşik − indeks) ÷ eğim; ikili eğimlerin %25/%75 yüzdelikleri aralığı verir.
  5. Operatör override'ı ve gerçek/beklenen süre oranının eğilimleri ayrıca raporlanır (insan tarafı belirtiler).
Etiketler (`tool_instances.removal_reason`) birikince `--export` ile LightGBM için özellik tablosu üretilir.

    python tool_wear.py                     # bütün aktif takım örnekleri
    python tool_wear.py --export features.parquet
"""
from __future__ import annotations

import argparse
import os

import numpy as np
import pandas as pd
import psycopg

WEAR_THRESHOLD = float(os.environ.get("WEAR_THRESHOLD", 1.35))
MODEL = "theil-sen-v1"

SEGMENTS = """
SELECT s.tool_instance_id, s.started_at, s.path_mm, s.cut_s, s.sce_j_per_mm, s.feed_override, s.time_ratio,
       s.material, s.thickness_mm, s.spindle_rpm, s.vib_1x_g, s.vib_rms_g, s.temp_spindle_max_c,
       ti.machine_id, ti.tool_no, ti.removed_at, ti.removal_reason, t.type AS tool_type, t.diameter_mm
FROM segments s
JOIN tool_instances ti ON ti.id = s.tool_instance_id
LEFT JOIN tools t ON t.id = ti.tool_id
WHERE {where}
ORDER BY s.tool_instance_id, s.started_at
"""


NUMERIC = ["path_mm", "cut_s", "sce_j_per_mm", "feed_override", "time_ratio", "thickness_mm", "spindle_rpm", "vib_1x_g",
           "vib_rms_g", "temp_spindle_max_c", "diameter_mm"]


def to_numeric(frame: pd.DataFrame) -> pd.DataFrame:
    """Tamamı NULL olan sütun `object`, NUMERIC sütun Decimal gelir; ikisi de hesabı düşürür."""
    frame[NUMERIC] = frame[NUMERIC].apply(pd.to_numeric).astype(float)
    return frame


def condition_key(frame: pd.DataFrame) -> pd.Series:
    return (frame["material"].fillna("?") + "|" + frame["thickness_mm"].round().astype("Int64").astype(str)
            + "|" + (frame["spindle_rpm"].fillna(0) // 2000).astype(int).astype(str))


def theil_sen(x: np.ndarray, y: np.ndarray) -> tuple[float, float, float] | None:
    if len(x) < 6:
        return None
    i, j = np.triu_indices(len(x), k=1)
    dx = x[j] - x[i]
    valid = dx > 1e-6
    if valid.sum() < 5:
        return None
    slopes = (y[j] - y[i])[valid] / dx[valid]
    return float(np.median(slopes)), float(np.percentile(slopes, 25)), float(np.percentile(slopes, 75))


def fleet_reference(frame: pd.DataFrame) -> pd.Series:
    """Her takım örneğinin her kovadaki ilk 5 segment medyanı → (tip, Ø, kova) başına medyan."""
    fresh = frame.groupby(["tool_instance_id", "cond"]).head(5)
    per_instance = fresh.groupby(["tool_type", "diameter_mm", "cond", "tool_instance_id"])["sce_j_per_mm"].median()
    return per_instance.groupby(level=["tool_type", "diameter_mm", "cond"]).median()


def analyse(frame: pd.DataFrame, fleet: pd.Series) -> dict | None:
    frame = frame.copy()
    frame["L_m"] = frame["path_mm"].fillna(0).cumsum() / 1000.0          # kümülatif kesim yolu (bütün segmentler)
    usable = frame[frame["sce_j_per_mm"].notna() & (frame["path_mm"] > 300)].copy()
    if usable.empty:
        return None
    refs = []
    for cond, group in usable.groupby("cond", sort=False):
        own = group["sce_j_per_mm"].head(5)
        if len(own) == 5:
            refs.append((cond, own.median()))
        else:
            key = (group["tool_type"].iloc[0], group["diameter_mm"].iloc[0], cond)
            refs.append((cond, fleet.get(key, np.nan)))
    usable["ref"] = usable["cond"].map(dict(refs))
    usable = usable[usable["ref"].notna() & (usable["ref"] > 0)]
    if len(usable) < 6:
        return None
    usable["ratio"] = usable["sce_j_per_mm"] / usable["ref"]
    usable["wear"] = usable["ratio"].rolling(5, min_periods=1).median()
    recent = usable.tail(40)
    fit = theil_sen(recent["L_m"].to_numpy(), recent["wear"].to_numpy())
    wear_index = float(usable["wear"].iloc[-1])
    rul = low = high = None
    if fit and fit[0] > 1e-5:
        remaining = max(WEAR_THRESHOLD - wear_index, 0.0)
        rul = remaining / fit[0]
        low = remaining / fit[2] if fit[2] > 1e-5 else None          # dik eğim → kısa ömür
        high = remaining / fit[1] if fit[1] > 1e-5 else None
    override = theil_sen(recent["L_m"].to_numpy(), recent["feed_override"].fillna(100).to_numpy())
    ratio_trend = theil_sen(recent["L_m"].to_numpy(), recent["time_ratio"].fillna(1).to_numpy())
    return {"wear_index": round(wear_index, 4), "rul_m": rul, "rul_low_m": low, "rul_high_m": high,
            "feed_override_trend": override[0] if override else None,
            "time_ratio_trend": ratio_trend[0] if ratio_trend else None, "points": int(len(usable))}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--export", help="Kapanmış takım örnekleri için özellik tablosu (parquet)")
    args = parser.parse_args()
    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        everything = pd.read_sql(SEGMENTS.format(where="s.sce_j_per_mm IS NOT NULL OR s.path_mm > 0"), connection)
        if everything.empty:
            return
        everything = to_numeric(everything)
        everything["cond"] = condition_key(everything)
        fleet = fleet_reference(everything[everything["sce_j_per_mm"].notna()])

        if args.export:
            rows = []
            for instance, frame in everything[everything["removed_at"].notna()].groupby("tool_instance_id"):
                result = analyse(frame, fleet) or {}
                rows.append({"tool_instance_id": instance, "machine_id": frame["machine_id"].iloc[0],
                             "tool_type": frame["tool_type"].iloc[0], "diameter_mm": frame["diameter_mm"].iloc[0],
                             "total_m": frame["path_mm"].sum() / 1000, "total_cut_h": frame["cut_s"].sum() / 3600,
                             "label": frame["removal_reason"].iloc[0], **result})
            pd.DataFrame(rows).to_parquet(args.export)
            print(f"{len(rows)} satır → {args.export}")
            return

        active = everything[everything["removed_at"].isna()]
        with connection.cursor() as cursor:
            for instance, frame in active.groupby("tool_instance_id"):
                result = analyse(frame, fleet)
                if not result:
                    continue
                cursor.execute(
                    "INSERT INTO tool_health (tool_instance_id, wear_index, feed_override_trend, time_ratio_trend, rul_m, "
                    "rul_low_m, rul_high_m, points, model) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (int(instance), result["wear_index"], result["feed_override_trend"], result["time_ratio_trend"],
                     result["rul_m"], result["rul_low_m"], result["rul_high_m"], result["points"], MODEL))
        connection.commit()


if __name__ == "__main__":
    main()
