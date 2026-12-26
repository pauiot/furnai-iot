"""Türkçe metin normalizasyonu, sayı/birim ve eksen/yön çözümleme modülü."""

from __future__ import annotations

import re

_TR_FOLD_MAP = str.maketrans({
    "ç": "c",
    "ğ": "g",
    "ı": "i",
    "ö": "o",
    "ş": "s",
    "ü": "u",
})

_FILLER_WORDS = {
    "lutfen",
    "simdi",
    "hemen",
    "biraz",
    "acaba",
    "su",
    "suanda",
    "suan",
    "bana",
    "haydi",
    "hadi",
    "ya",
}

_UNITS_ONE_TO_NINE = {
    "sifir": 0,
    "bir": 1,
    "iki": 2,
    "uc": 3,
    "dort": 4,
    "bes": 5,
    "alti": 6,
    "yedi": 7,
    "sekiz": 8,
    "dokuz": 9,
}

_TENS = {
    "on": 10,
    "yirmi": 20,
    "otuz": 30,
    "kirk": 40,
    "elli": 50,
    "altmis": 60,
    "yetmis": 70,
    "seksen": 80,
    "doksan": 90,
}

_MULTIPLIERS = {
    "yuz": 100,
    "bin": 1000,
}


def tr_lower(text: str) -> str:
    """Türkçe kurallarına uygun küçük harfe çevirme (İ->i, I->ı)."""
    return text.replace("İ", "i").replace("I", "ı").lower()


def tr_fold(text: str) -> str:
    """Türkçe karakterleri ASCII karşılıklarına dönüştürür."""
    return tr_lower(text).translate(_TR_FOLD_MAP)


def normalize_text(text: str) -> str:
    """Komut metnini Türkçe STT varyasyonlarından arındırıp normalize eder."""
    folded = tr_fold(text or "")
    # Kesme işaretlerini sil (spindle'ı -> spindlei -> spindle, X'i -> xi)
    folded = folded.replace("'", "").replace("’", "").replace("`", "")
    # Sayılar dışındaki noktalama işaretlerini boşluğa çevir
    folded = re.sub(r"(?<!\d)[.,;:!?()\[\]{}\"\\/]+|[.,;:!?()\[\]{}\"\\/]+(?!\d)", " ", folded)
    folded = re.sub(r"\s+", " ", folded).strip()

    # Spindle yazım/telaffuz varyasyonlarını tekleştir
    folded = re.sub(
        r"\b(spind[iuoae]?l[ei]?|ispind[iuoae]?l[ei]?|spindle[yi]?|spindli|spindlei|spindili)\b",
        "spindle",
        folded,
    )
    folded = re.sub(r"\bspindle(i|yi|e|ye|a|in|ini)\b", "spindle", folded)
    folded = re.sub(r"\bbicag(i|a|in|ini)?\b", "bicak", folded)
    folded = re.sub(r"\bfrezey(i|e)?\b", "freze", folded)
    folded = re.sub(r"\btakim(i|a|in|ini)?\b", "takim", folded)
    folded = re.sub(r"\bmakiney(i|e)?\b", "makine", folded)
    folded = re.sub(r"\bmakinay(i|a)?\b", "makine", folded)
    folded = re.sub(r"\bbekleme(ye|de)?\b", "bekleme", folded)
    folded = re.sub(r"\bsifir(a|i|da)?\b", "sifir", folded)
    folded = re.sub(r"\beks(en|eni|eninde|ene)?\b", "eksen", folded)

    # Birim normalizasyonu
    folded = re.sub(r"\b(milimetre|milimetresi|milim|mm)\b", "mm", folded)
    folded = re.sub(r"\b(santimetre|santimetresi|santim|cm)\b", "cm", folded)

    # Sayı ile birleşik yazılmış birimleri ayır (örn. 20mm -> 20 mm)
    folded = re.sub(r"(\d)(mm|cm)\b", r"\1 \2", folded)
    folded = re.sub(r"\s+", " ", folded).strip()
    return folded


def strip_filler_words(normalized_text: str) -> str:
    tokens = [tok for tok in normalized_text.split() if tok not in _FILLER_WORDS]
    return " ".join(tokens)


def _parse_turkish_number_words(tokens: list[str]) -> float | None:
    if not tokens:
        return None
    total = 0.0
    current = 0.0
    saw_number = False
    has_fraction = False

    for tok in tokens:
        if tok == "yarim":
            current += 0.5
            saw_number = True
            has_fraction = True
        elif tok == "bucuk":
            if saw_number:
                current += 0.5
                has_fraction = True
            else:
                current = 0.5
                saw_number = True
                has_fraction = True
        elif tok in _UNITS_ONE_TO_NINE:
            current += _UNITS_ONE_TO_NINE[tok]
            saw_number = True
        elif tok in _TENS:
            current += _TENS[tok]
            saw_number = True
        elif tok in _MULTIPLIERS:
            mult = _MULTIPLIERS[tok]
            if current == 0:
                current = 1.0
            total += current * mult
            current = 0.0
            saw_number = True
        else:
            break

    if not saw_number:
        return None
    val = total + current
    if has_fraction and val == 0:
        return 0.5
    return val


def extract_distance_mm(text: str) -> tuple[float | None, str | None]:
    """Metinden pozitif mesafe (mm cinsinden) ve algılanan birimi çıkarır."""
    norm = normalize_text(text)
    if not norm:
        return None, None

    num_match = re.search(r"(-?\d+(?:[.,]\d+)?)\s*(mm|cm)?\b", norm)
    if num_match:
        raw_num = num_match.group(1).replace(",", ".")
        unit = num_match.group(2) or "mm"
        try:
            value = float(raw_num)
        except ValueError:
            return None, None
        if value <= 0:
            return None, unit
        distance_mm = value * 10.0 if unit == "cm" else value
        return round(distance_mm, 3), unit

    tokens = norm.split()
    number_tokens_set = set(_UNITS_ONE_TO_NINE) | set(_TENS) | set(_MULTIPLIERS) | {"bucuk", "yarim"}

    for idx, tok in enumerate(tokens):
        if tok in number_tokens_set:
            span: list[str] = []
            end_idx = idx
            while end_idx < len(tokens) and tokens[end_idx] in number_tokens_set:
                span.append(tokens[end_idx])
                end_idx += 1
            parsed = _parse_turkish_number_words(span)
            if parsed is None or parsed <= 0:
                return None, None
            unit = "mm"
            if end_idx < len(tokens) and tokens[end_idx] in {"mm", "cm"}:
                unit = tokens[end_idx]
            if idx > 0 and tokens[idx - 1] in {"eksi", "negatif"}:
                return None, unit
            distance_mm = parsed * 10.0 if unit == "cm" else parsed
            return round(distance_mm, 3), unit

    return None, None


def parse_axis_and_direction(text: str) -> tuple[str | None, int | None, str | None, float]:
    """Metinden eksen (X/Y/Z), yön (+1/-1), Türkçe yön etiketi ve skor çıkarır."""
    norm = normalize_text(text)
    if not norm:
        return None, None, None, 0.0

    tokens = norm.split()

    axis: str | None = None
    explicit_axis = False
    for i, tok in enumerate(tokens):
        if tok in {"x", "iks", "xi", "xe", "xeksen"} or (
            tok == "eksen" and i > 0 and tokens[i - 1] in {"x", "iks"}
        ):
            axis = "X"
            explicit_axis = True
            break
        if tok in {"y", "ye", "yi", "yeksen"} or (
            tok == "eksen" and i > 0 and tokens[i - 1] == "y"
        ):
            axis = "Y"
            explicit_axis = True
            break
        if tok in {"z", "ze", "zi", "zeksen"} or (
            tok == "eksen" and i > 0 and tokens[i - 1] == "z"
        ):
            axis = "Z"
            explicit_axis = True
            break

    direction_rules: list[tuple[set[str], int, str, str | None]] = [
        ({"saga", "sag", "sagina"}, 1, "sağa", "X"),
        ({"sola", "sol", "soluna"}, -1, "sola", "X"),
        ({"ileri", "ileriye", "arkaya"}, 1, "ileri", "Y"),
        ({"geri", "geriye", "one"}, -1, "geri", "Y"),
        ({"yukari", "yukariya", "kaldir", "kaldirin"}, 1, "yukarı", "Z"),
        ({"asagi", "asagiya", "indir", "indirin"}, -1, "aşağı", "Z"),
        ({"arti", "pozitif"}, 1, "artı yönde", None),
        ({"eksi", "negatif"}, -1, "eksi yönde", None),
    ]

    direction: int | None = None
    direction_label: str | None = None
    inferred_axis: str | None = None

    for tok in tokens:
        for vocab, sign, label, inf_axis in direction_rules:
            if tok in vocab:
                direction = sign
                direction_label = label
                inferred_axis = inf_axis
                break
        if direction is not None:
            break

    if axis is None and inferred_axis is not None:
        axis = inferred_axis

    if axis is not None and direction is not None:
        score = 0.98 if explicit_axis else 0.94
        return axis, direction, direction_label, score
    if axis is not None or direction is not None:
        return axis, direction, direction_label, 0.80
    return None, None, None, 0.0
