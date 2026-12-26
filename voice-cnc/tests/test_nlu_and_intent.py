"""Türkçe NLU ve saf IntentEngine (Hetzner sunucu tarafı) testleri."""

from __future__ import annotations

import time

import pytest

from server.intent_engine import IntentEngine
from server.turkish_nlu import extract_distance_mm, normalize_text, parse_axis_and_direction, tr_lower
from shared.protocol import CNCAction


def test_turkish_case_and_normalization():
    assert tr_lower("İPTAL VE IŞIK") == "iptal ve ışık"
    assert normalize_text("Spindle'ı Kaldır") == "spindle kaldir"
    assert normalize_text("İspindil Aç") == "spindle ac"
    assert normalize_text("X ekseninde 25 milimetre sağa") == "x eksen 25 mm saga"


def test_turkish_distance_extraction():
    assert extract_distance_mm("25 milimetre") == (25.0, "mm")
    assert extract_distance_mm("2,5 cm") == (25.0, "cm")
    assert extract_distance_mm("yirmi beş milimetre") == (25.0, "mm")
    assert extract_distance_mm("iki buçuk santim") == (25.0, "cm")
    assert extract_distance_mm("yarım santim") == (5.0, "cm")
    assert extract_distance_mm("0 mm")[0] is None
    assert extract_distance_mm("-10 mm")[0] is None


def test_axis_and_direction_parsing():
    assert parse_axis_and_direction("X ekseninde sağa git")[:3] == ("X", 1, "sağa")
    assert parse_axis_and_direction("sola 15 mm git")[:3] == ("X", -1, "sola")
    assert parse_axis_and_direction("Y ileri 20 mm")[:3] == ("Y", 1, "ileri")
    assert parse_axis_and_direction("geri gel")[:3] == ("Y", -1, "geri")
    assert parse_axis_and_direction("Z ekseninde 10 mm aşağı in")[:3] == ("Z", -1, "aşağı")


@pytest.mark.parametrize(
    "phrase,expected_cmd,expected_intent,expected_action",
    [
        ("başlat", "MAKINE_BASLAT", "MAKINE_BASLAT", CNCAction.START),
        ("makineyi başlat", "MAKINE_BASLAT", "MAKINE_BASLAT", CNCAction.START),
        ("durdur", "MAKINE_DURDUR", "MAKINE_DURDUR", CNCAction.STOP),
        ("beklemeye al", "MAKINE_BEKLET", "MAKINE_BEKLET", CNCAction.FEED_HOLD),
        ("devam et", "MAKINE_DEVAM_ET", "MAKINE_DEVAM_ET", CNCAction.RESUME),
        ("bıçağı çek", "SPINDLE_KALDIR", "SPINDLE_SAFE_Z", CNCAction.RAISE_SAFE_Z),
        ("frezeyi kaldır", "SPINDLE_KALDIR", "SPINDLE_SAFE_Z", CNCAction.RAISE_SAFE_Z),
        ("spindle'ı kaldır", "SPINDLE_KALDIR", "SPINDLE_SAFE_Z", CNCAction.RAISE_SAFE_Z),
        ("spindıl kaldır", "SPINDLE_KALDIR", "SPINDLE_SAFE_Z", CNCAction.RAISE_SAFE_Z),
        ("spindle aç", "SPINDLE_AC", "SPINDLE_AC", CNCAction.SPINDLE_ON),
        ("spindle kapat", "SPINDLE_KAPAT", "SPINDLE_KAPAT", CNCAction.SPINDLE_OFF),
        ("sıfıra git", "SIFIRA_GIT", "SIFIRA_GIT", CNCAction.GO_TO_ZERO),
        ("durum ne", "DURUM_SORGULA", "DURUM_SORGULA", CNCAction.GET_STATUS),
    ],
)
def test_canonical_commands(
    phrase: str,
    expected_cmd: str,
    expected_intent: str,
    expected_action: CNCAction,
):
    eng = IntentEngine()
    dec = eng.analyze(phrase)
    assert dec.should_dispatch_to_pi is True
    assert dec.anlasilan_komut == expected_cmd
    assert dec.niyet == expected_intent
    assert dec.action == expected_action


def test_disambiguation_critical_pairs():
    eng = IntentEngine()

    r1 = eng.analyze("durum ne")
    assert r1.anlasilan_komut == "DURUM_SORGULA"
    assert r1.action == CNCAction.GET_STATUS

    r2 = eng.analyze("frezeyi kaldır")
    assert r2.anlasilan_komut == "SPINDLE_KALDIR"
    assert r2.action == CNCAction.RAISE_SAFE_Z

    r3 = eng.analyze("Z ekseninde 10 mm yukarı git")
    assert r3.anlasilan_komut == "EKSEN_HAREKET"
    assert r3.action == CNCAction.MOVE_AXIS
    assert r3.parametreler["mesafe_mm"] == 10.0

    assert eng.analyze("spindle aç").action == CNCAction.SPINDLE_ON
    assert eng.analyze("spindle kapat").action == CNCAction.SPINDLE_OFF

    # Whisper 1 harf hatalı çıktılar: "Fırzeyi kaldır." ve "Başkat?"
    r_fuzzy = eng.analyze("Fırzeyi kaldır.", stt_confidence=0.70)
    assert r_fuzzy.should_dispatch_to_pi is True
    assert r_fuzzy.anlasilan_komut == "SPINDLE_KALDIR"
    assert r_fuzzy.action == CNCAction.RAISE_SAFE_Z

    r_baskat = eng.analyze("Başkat?", stt_confidence=0.70)
    assert r_baskat.should_dispatch_to_pi is True
    assert r_baskat.anlasilan_komut == "MAKINE_BASLAT"
    assert r_baskat.action == CNCAction.START


def test_two_step_pending_distance_flow():
    eng = IntentEngine()

    # RUN durumundayken mesafe sormadan reddetmeli
    dec_run = eng.analyze("X ekseninde sağa git", machine_status={"durum": "RUN"})
    assert dec_run.should_dispatch_to_pi is False
    assert dec_run.local_durum == "REDDEDILDI_DURUM"
    assert eng.get_pending_status() is None

    # IDLE durumunda mesafe sormalı
    q1 = eng.analyze("X ekseninde sağa git", machine_status={"durum": "IDLE"})
    assert q1.should_dispatch_to_pi is False
    assert q1.local_durum == "MESAFE_BEKLENIYOR"
    assert "ne kadar gideyim" in (q1.soru or "")

    a1 = eng.analyze("yirmi beş milimetre")
    assert a1.should_dispatch_to_pi is True
    assert a1.action == CNCAction.MOVE_AXIS
    assert a1.parametreler["eksen"] == "X"
    assert a1.parametreler["yon"] == "+"
    assert a1.parametreler["mesafe_mm"] == 25.0
    assert eng.get_pending_status() is None

    # İptal
    q2 = eng.analyze("Z ekseninde aşağı git", machine_status={"durum": "IDLE"})
    assert q2.local_durum == "MESAFE_BEKLENIYOR"
    c2 = eng.analyze("iptal")
    assert c2.should_dispatch_to_pi is False
    assert c2.local_durum == "IPTAL_EDILDI"
    assert eng.get_pending_status() is None

    # Bekleyen soru varken "durdur" gelirse soruyu kesmeli
    q3 = eng.analyze("Y ekseninde ileri git", machine_status={"durum": "IDLE"})
    assert q3.local_durum == "MESAFE_BEKLENIYOR"
    s3 = eng.analyze("durdur")
    assert s3.should_dispatch_to_pi is True
    assert s3.action == CNCAction.STOP
    assert eng.get_pending_status() is None


def test_pending_timeout_and_low_confidence():
    eng = IntentEngine(pending_timeout_sec=0.01)
    assert eng.analyze("X ekseninde sağa git").local_durum == "MESAFE_BEKLENIYOR"
    time.sleep(0.03)
    after = eng.analyze("20 milimetre")
    assert after.should_dispatch_to_pi is False
    assert after.local_durum == "ANLASILAMADI"

    low = eng.analyze("makineyi başlat", stt_confidence=0.30)
    assert low.should_dispatch_to_pi is False
    assert low.local_durum == "ANLASILAMADI"
