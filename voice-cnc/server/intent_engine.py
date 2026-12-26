"""Saf Türkçe niyet (intent) ve 2 adımlı 'Ne kadar gideyim?' karar motoru.

Doğrudan CNC sürücüsüne dokunmaz; yürütülecek standart CNCAction'ı üretir
ve server/main.py bunu WebSocket üzerinden Raspberry Pi ajanına iletir.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from rapidfuzz import fuzz

from server.config import settings
from server.turkish_nlu import (
    extract_distance_mm,
    normalize_text,
    parse_axis_and_direction,
    strip_filler_words,
)
from shared.protocol import CNCAction


@dataclass
class PendingMove:
    axis: str
    direction: int
    direction_label: str
    created_at: float
    original_command: str


@dataclass
class IntentDecision:
    verilen_komut: str
    anlasilan_komut: str | None
    niyet: str | None
    parametreler: dict
    anlama_orani: dict
    should_dispatch_to_pi: bool
    action: CNCAction | None = None
    local_durum: str | None = None
    cnc_yaniti: str | None = None
    soru: str | None = None


INTENT_PHRASES: dict[str, tuple[str, CNCAction | None, list[str]]] = {
    "MAKINE_BASLAT": (
        "MAKINE_BASLAT",
        CNCAction.START,
        [
            "baslat",
            "makine baslat",
            "isi baslat",
            "calistir",
            "makine calistir",
            "kesimi baslat",
            "programi baslat",
        ],
    ),
    "MAKINE_DURDUR": (
        "MAKINE_DURDUR",
        CNCAction.STOP,
        [
            "durdur",
            "makine durdur",
            "isi durdur",
            "kesimi durdur",
            "bitir",
            "stop",
            "hemen durdur",
        ],
    ),
    "MAKINE_BEKLET": (
        "MAKINE_BEKLET",
        CNCAction.FEED_HOLD,
        [
            "beklemeye al",
            "bekleme al",
            "makine bekleme al",
            "duraklat",
            "bekle",
            "beklet",
            "makine beklet",
            "mola",
        ],
    ),
    "MAKINE_DEVAM_ET": (
        "MAKINE_DEVAM_ET",
        CNCAction.RESUME,
        [
            "devam et",
            "devam",
            "kaldigin yerden devam et",
            "kaldigin yerden devam",
            "surdur",
            "devam ettir",
        ],
    ),
    "SPINDLE_KALDIR": (
        "SPINDLE_SAFE_Z",
        CNCAction.RAISE_SAFE_Z,
        [
            "bicak cek",
            "bicak kaldir",
            "freze cek",
            "freze kaldir",
            "spindle kaldir",
            "spindle cek",
            "spindle yukari al",
            "spindle yukari kaldir",
            "freze yukari al",
            "bicak yukari al",
            "takim kaldir",
            "takim cek",
            "safe z",
        ],
    ),
    "SPINDLE_AC": (
        "SPINDLE_AC",
        CNCAction.SPINDLE_ON,
        [
            "spindle ac",
            "spindle calistir",
            "spindle baslat",
            "freze ac",
            "freze motorunu ac",
            "bicak calistir",
            "motoru ac",
        ],
    ),
    "SPINDLE_KAPAT": (
        "SPINDLE_KAPAT",
        CNCAction.SPINDLE_OFF,
        [
            "spindle kapat",
            "spindle durdur",
            "freze kapat",
            "freze motorunu kapat",
            "bicak kapat",
            "motoru kapat",
        ],
    ),
    "SIFIRA_GIT": (
        "SIFIRA_GIT",
        CNCAction.GO_TO_ZERO,
        [
            "sifir git",
            "sifir konumuna git",
            "sifir noktasina git",
            "baslangica git",
            "baslangic konumuna git",
            "baslangica don",
            "sifira don",
        ],
    ),
    "DURUM_SORGULA": (
        "DURUM_SORGULA",
        CNCAction.GET_STATUS,
        [
            "durum ne",
            "durum sorgula",
            "makine ne durumda",
            "makine durumu",
            "neredeyiz",
            "konum ne",
            "konumu soyle",
            "pozisyon ne",
        ],
    ),
    "IPTAL": (
        "IPTAL",
        None,
        [
            "iptal",
            "iptal et",
            "vazgec",
            "vazgectim",
            "bosver",
            "geri al",
        ],
    ),
}

_STOP_PRIORITY_INTENTS = {"MAKINE_DURDUR", "MAKINE_BEKLET"}
_SPINDLE_WORDS = {"spindle", "freze", "bicak", "takim", "motor", "kafa", "uc", "kesici"}
_LIFT_WORDS = {"kaldir", "cek", "yukari"}
_MOVE_HINT_WORDS = {"git", "hareket", "kaydir", "ilerle", "gotur", "eksen", "mm", "cm"}


class IntentEngine:
    """Türkçe metni analiz eder ve Raspberry Pi'ye gönderilecek CNCAction kararını üretir."""

    def __init__(self, pending_timeout_sec: float | None = None) -> None:
        self._lock = threading.Lock()
        self.pending_timeout_sec = (
            settings.pending_question_timeout_sec
            if pending_timeout_sec is None
            else pending_timeout_sec
        )
        self._pending_move: PendingMove | None = None

    def _expire_pending_if_needed(self) -> None:
        if self._pending_move is None:
            return
        if (time.monotonic() - self._pending_move.created_at) > self.pending_timeout_sec:
            self._pending_move = None

    def get_pending_status(self) -> dict | None:
        with self._lock:
            self._expire_pending_if_needed()
            if self._pending_move is None:
                return None
            remaining = max(
                0.0,
                round(self.pending_timeout_sec - (time.monotonic() - self._pending_move.created_at), 1),
            )
            return {
                "eksen": self._pending_move.axis,
                "yon": "+" if self._pending_move.direction > 0 else "-",
                "yon_etiketi": self._pending_move.direction_label,
                "kalan_sure_sn": remaining,
                "soru": f"{self._pending_move.axis} ekseninde {self._pending_move.direction_label} ne kadar gideyim? (mm)",
            }

    def clear_pending(self) -> None:
        with self._lock:
            self._pending_move = None

    @staticmethod
    def _match_canonical_intent(cleaned_text: str) -> tuple[str | None, str | None, CNCAction | None, float]:
        if not cleaned_text:
            return None, None, None, 0.0

        best_cmd: str | None = None
        best_niyet: str | None = None
        best_action: CNCAction | None = None
        best_score = 0.0

        for cmd_name, (niyet_name, action, phrases) in INTENT_PHRASES.items():
            for phrase in phrases:
                if cleaned_text == phrase:
                    return cmd_name, niyet_name, action, 1.0
                r_score = fuzz.ratio(cleaned_text, phrase) / 100.0
                t_score = fuzz.token_sort_ratio(cleaned_text, phrase) / 100.0
                score = max(r_score, t_score * 0.98)
                if score > best_score:
                    best_score = score
                    best_cmd = cmd_name
                    best_niyet = niyet_name
                    best_action = action

        return best_cmd, best_niyet, best_action, round(best_score, 4)

    @staticmethod
    def _confidence_dict(stt_score: float, intent_score: float) -> dict:
        stt_c = round(max(0.0, min(1.0, stt_score)), 4)
        int_c = round(max(0.0, min(1.0, intent_score)), 4)
        overall = round(0.45 * stt_c + 0.55 * int_c, 4)
        return {"stt_skoru": stt_c, "niyet_skoru": int_c, "genel_oran": overall}

    @staticmethod
    def _is_confidence_sufficient(cmd_name: str | None, stt_score: float, intent_score: float) -> bool:
        if stt_score < settings.min_stt_confidence:
            return False
        if intent_score < settings.min_intent_confidence:
            return False
        overall = 0.45 * max(0.0, min(1.0, stt_score)) + 0.55 * max(0.0, min(1.0, intent_score))
        threshold = (
            settings.confidence_stop_threshold
            if cmd_name in _STOP_PRIORITY_INTENTS
            else settings.confidence_execute_threshold
        )
        return overall >= threshold

    @staticmethod
    def _is_spindle_lift_phrase(cleaned_text: str, distance_mm: float | None, axis: str | None) -> bool:
        tokens = set(cleaned_text.split())
        if not (tokens & _LIFT_WORDS):
            return False
        if distance_mm is not None:
            return False
        if axis in {"X", "Y"}:
            return False
        if tokens & _SPINDLE_WORDS:
            return True
        return any(
            fuzz.ratio(tok, sw) >= 75
            for tok in tokens
            for sw in (
                "spindle",
                "freze",
                "frezeyi",
                "bicak",
                "bicagi",
                "takim",
                "takimi",
                "motor",
                "motoru",
                "kafa",
                "kafayi",
            )
        )

    def _finish_canonical(
        self,
        *,
        cmd_name: str,
        niyet_name: str,
        action: CNCAction | None,
        intent_score: float,
        raw_text: str,
        stt_confidence: float,
    ) -> IntentDecision:
        conf = self._confidence_dict(stt_confidence, intent_score)
        if not self._is_confidence_sufficient(cmd_name, stt_confidence, intent_score):
            return IntentDecision(
                verilen_komut=raw_text,
                anlasilan_komut=cmd_name if intent_score >= 0.45 else None,
                niyet=niyet_name if intent_score >= 0.45 else None,
                parametreler={},
                anlama_orani=conf,
                should_dispatch_to_pi=False,
                local_durum="ANLASILAMADI",
                cnc_yaniti=(
                    f"Anlama oranı yetersiz (STT={stt_confidence:.2f}, Niyet={intent_score:.2f}). "
                    "Güvenlik gereği komut gönderilmedi."
                ),
            )

        if cmd_name == "IPTAL" or action is None:
            return IntentDecision(
                verilen_komut=raw_text,
                anlasilan_komut="IPTAL",
                niyet="IPTAL",
                parametreler={},
                anlama_orani=conf,
                should_dispatch_to_pi=False,
                local_durum="IPTAL_EDILDI",
                cnc_yaniti="Bekleyen bir soru yoktu; işlem yapılmadı.",
            )

        return IntentDecision(
            verilen_komut=raw_text,
            anlasilan_komut=cmd_name,
            niyet=niyet_name,
            parametreler={},
            anlama_orani=conf,
            should_dispatch_to_pi=True,
            action=action,
        )

    def analyze(
        self,
        text: str,
        *,
        stt_confidence: float = 1.0,
        machine_status: dict | None = None,
    ) -> IntentDecision:
        """Gelen Türkçe metni analiz edip karar nesnesi döndürür."""
        with self._lock:
            self._expire_pending_if_needed()
            raw_text = (text or "").strip()
            norm = normalize_text(raw_text)
            cleaned = strip_filler_words(norm)

            if not cleaned:
                return IntentDecision(
                    verilen_komut=raw_text,
                    anlasilan_komut=None,
                    niyet=None,
                    parametreler={},
                    anlama_orani=self._confidence_dict(stt_confidence, 0.0),
                    should_dispatch_to_pi=False,
                    local_durum="ANLASILAMADI",
                    cnc_yaniti="Boş veya anlaşılamayan komut.",
                )

            # 1) Bekleyen "Ne kadar gideyim?" sorusu varsa önce onu çöz
            if self._pending_move is not None:
                pending = self._pending_move
                canon_cmd, canon_niyet, canon_action, canon_score = self._match_canonical_intent(cleaned)

                if canon_cmd == "MAKINE_DURDUR" and self._is_confidence_sufficient(
                    canon_cmd, stt_confidence, canon_score
                ):
                    self._pending_move = None
                    return IntentDecision(
                        verilen_komut=raw_text,
                        anlasilan_komut=canon_cmd,
                        niyet=canon_niyet,
                        parametreler={},
                        anlama_orani=self._confidence_dict(stt_confidence, canon_score),
                        should_dispatch_to_pi=True,
                        action=canon_action,
                    )

                if canon_cmd == "IPTAL" and self._is_confidence_sufficient(
                    canon_cmd, stt_confidence, canon_score
                ):
                    self._pending_move = None
                    return IntentDecision(
                        verilen_komut=raw_text,
                        anlasilan_komut="IPTAL",
                        niyet="IPTAL",
                        parametreler={"iptal_edilen_eksen": pending.axis},
                        anlama_orani=self._confidence_dict(stt_confidence, canon_score),
                        should_dispatch_to_pi=False,
                        local_durum="IPTAL_EDILDI",
                        cnc_yaniti=f"{pending.axis} ekseni hareket komutu iptal edildi.",
                    )

                distance_mm, unit = extract_distance_mm(cleaned)
                if distance_mm is not None:
                    niyet_skoru = 0.98
                    niyet_adi = (
                        f"EKSEN_HAREKET_{pending.axis}_"
                        f"{'POZITIF' if pending.direction > 0 else 'NEGATIF'}"
                    )
                    conf = self._confidence_dict(stt_confidence, niyet_skoru)
                    if not self._is_confidence_sufficient("EKSEN_HAREKET", stt_confidence, niyet_skoru):
                        return IntentDecision(
                            verilen_komut=raw_text,
                            anlasilan_komut="EKSEN_HAREKET",
                            niyet=niyet_adi,
                            parametreler={
                                "eksen": pending.axis,
                                "yon": "+" if pending.direction > 0 else "-",
                                "mesafe_mm": distance_mm,
                            },
                            anlama_orani=conf,
                            should_dispatch_to_pi=False,
                            local_durum="ANLASILAMADI",
                            cnc_yaniti="Ses tanıma güven skoru düşük olduğu için hareket gönderilmedi.",
                            soru=f"{pending.axis} ekseninde {pending.direction_label} ne kadar gideyim? (mm)",
                        )

                    self._pending_move = None
                    return IntentDecision(
                        verilen_komut=raw_text,
                        anlasilan_komut="EKSEN_HAREKET",
                        niyet=niyet_adi,
                        parametreler={
                            "eksen": pending.axis,
                            "yon": "+" if pending.direction > 0 else "-",
                            "mesafe_mm": distance_mm,
                            "birim": unit,
                        },
                        anlama_orani=conf,
                        should_dispatch_to_pi=True,
                        action=CNCAction.MOVE_AXIS,
                    )

                if canon_cmd is not None and canon_score >= 0.85 and stt_confidence >= settings.min_stt_confidence:
                    self._pending_move = None
                else:
                    soru = (
                        f"Mesafeyi anlayamadım. {pending.axis} ekseninde {pending.direction_label} "
                        "kaç milimetre gideyim? (İptal için 'iptal' deyin)"
                    )
                    return IntentDecision(
                        verilen_komut=raw_text,
                        anlasilan_komut="EKSEN_HAREKET",
                        niyet=(
                            f"EKSEN_HAREKET_{pending.axis}_"
                            f"{'POZITIF' if pending.direction > 0 else 'NEGATIF'}"
                        ),
                        parametreler={
                            "eksen": pending.axis,
                            "yon": "+" if pending.direction > 0 else "-",
                            "mesafe_mm": None,
                        },
                        anlama_orani=self._confidence_dict(stt_confidence, 0.4),
                        should_dispatch_to_pi=False,
                        local_durum="MESAFE_BEKLENIYOR",
                        soru=soru,
                    )

            # 2) Normal komut çözümleme
            distance_mm, unit = extract_distance_mm(cleaned)
            axis, direction, direction_label, move_score = parse_axis_and_direction(cleaned)
            canon_cmd, canon_niyet, canon_action, canon_score = self._match_canonical_intent(cleaned)

            if self._is_spindle_lift_phrase(cleaned, distance_mm, axis):
                if canon_cmd != "SPINDLE_KALDIR" or canon_score < 0.85:
                    canon_cmd = "SPINDLE_KALDIR"
                    canon_niyet = "SPINDLE_SAFE_Z"
                    canon_action = CNCAction.RAISE_SAFE_Z
                    canon_score = max(canon_score, 0.94)
                return self._finish_canonical(
                    cmd_name=canon_cmd,
                    niyet_name=canon_niyet or "SPINDLE_SAFE_Z",
                    action=canon_action,
                    intent_score=canon_score,
                    raw_text=raw_text,
                    stt_confidence=stt_confidence,
                )

            tokens = set(cleaned.split())
            has_jog_hint = bool(axis is not None and (direction is not None or (tokens & _MOVE_HINT_WORDS)))
            prefer_move = False
            if axis is not None and direction is not None:
                if distance_mm is not None:
                    prefer_move = True
                elif canon_cmd not in {
                    "MAKINE_DURDUR",
                    "MAKINE_BASLAT",
                    "MAKINE_BEKLET",
                    "MAKINE_DEVAM_ET",
                    "SIFIRA_GIT",
                    "SPINDLE_AC",
                    "SPINDLE_KAPAT",
                    "DURUM_SORGULA",
                }:
                    prefer_move = True
                elif move_score > canon_score:
                    prefer_move = True
            elif has_jog_hint and (canon_score < 0.85):
                prefer_move = True

            if prefer_move:
                if axis is not None and direction is None:
                    return IntentDecision(
                        verilen_komut=raw_text,
                        anlasilan_komut="EKSEN_HAREKET",
                        niyet=f"EKSEN_HAREKET_{axis}_BELIRSIZ",
                        parametreler={"eksen": axis, "yon": None, "mesafe_mm": distance_mm},
                        anlama_orani=self._confidence_dict(stt_confidence, move_score),
                        should_dispatch_to_pi=False,
                        local_durum="YON_BEKLENIYOR",
                        soru=f"{axis} ekseninde hangi yöne hareket edeyim? (sağa, sola, ileri, geri, yukarı, aşağı)",
                    )

                assert axis is not None and direction is not None and direction_label is not None
                niyet_adi = f"EKSEN_HAREKET_{axis}_{'POZITIF' if direction > 0 else 'NEGATIF'}"
                conf = self._confidence_dict(stt_confidence, move_score)
                if not self._is_confidence_sufficient("EKSEN_HAREKET", stt_confidence, move_score):
                    return IntentDecision(
                        verilen_komut=raw_text,
                        anlasilan_komut="EKSEN_HAREKET",
                        niyet=niyet_adi,
                        parametreler={
                            "eksen": axis,
                            "yon": "+" if direction > 0 else "-",
                            "mesafe_mm": distance_mm,
                        },
                        anlama_orani=conf,
                        should_dispatch_to_pi=False,
                        local_durum="ANLASILAMADI",
                        cnc_yaniti="Güven oranı eşik değerin altında kaldığı için komut gönderilmedi.",
                    )

                if distance_mm is None:
                    cur_state = (machine_status or {}).get("durum")
                    if cur_state and cur_state != "IDLE":
                        return IntentDecision(
                            verilen_komut=raw_text,
                            anlasilan_komut="EKSEN_HAREKET",
                            niyet=niyet_adi,
                            parametreler={
                                "eksen": axis,
                                "yon": "+" if direction > 0 else "-",
                                "mesafe_mm": None,
                            },
                            anlama_orani=conf,
                            should_dispatch_to_pi=False,
                            local_durum="REDDEDILDI_DURUM",
                            cnc_yaniti=f"Eksen hareketi sadece IDLE durumunda izinlidir (Mevcut: {cur_state}).",
                        )

                    self._pending_move = PendingMove(
                        axis=axis,
                        direction=direction,
                        direction_label=direction_label,
                        created_at=time.monotonic(),
                        original_command=raw_text,
                    )
                    return IntentDecision(
                        verilen_komut=raw_text,
                        anlasilan_komut="EKSEN_HAREKET",
                        niyet=niyet_adi,
                        parametreler={
                            "eksen": axis,
                            "yon": "+" if direction > 0 else "-",
                            "mesafe_mm": None,
                        },
                        anlama_orani=conf,
                        should_dispatch_to_pi=False,
                        local_durum="MESAFE_BEKLENIYOR",
                        soru=f"{axis} ekseninde {direction_label} ne kadar gideyim? (mm)",
                    )

                return IntentDecision(
                    verilen_komut=raw_text,
                    anlasilan_komut="EKSEN_HAREKET",
                    niyet=niyet_adi,
                    parametreler={
                        "eksen": axis,
                        "yon": "+" if direction > 0 else "-",
                        "mesafe_mm": distance_mm,
                        "birim": unit,
                    },
                    anlama_orani=conf,
                    should_dispatch_to_pi=True,
                    action=CNCAction.MOVE_AXIS,
                )

            if canon_cmd is not None and canon_niyet is not None:
                return self._finish_canonical(
                    cmd_name=canon_cmd,
                    niyet_name=canon_niyet,
                    action=canon_action,
                    intent_score=canon_score,
                    raw_text=raw_text,
                    stt_confidence=stt_confidence,
                )

            return IntentDecision(
                verilen_komut=raw_text,
                anlasilan_komut=None,
                niyet=None,
                parametreler={},
                anlama_orani=self._confidence_dict(stt_confidence, canon_score),
                should_dispatch_to_pi=False,
                local_durum="ANLASILAMADI",
                cnc_yaniti="Komut tanımlı CNC komutlarıyla eşleşmedi.",
            )
