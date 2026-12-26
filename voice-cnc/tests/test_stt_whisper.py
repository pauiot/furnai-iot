"""Whisper sessizlik ve halüsinasyon koruması birim testleri."""

from __future__ import annotations

import io
import math
import struct
import wave
from types import SimpleNamespace

import pytest

from server.stt_whisper import (
    STTError,
    WhisperSTT,
    _logprob_to_confidence,
    analyze_wav_pcm16,
    is_whisper_hallucination,
    trim_wav_silence,
)


def _make_wav(duration_sec: float = 1.0, amplitude: float = 0.0, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    n_samples = int(duration_sec * sample_rate)
    frames = bytearray()
    for i in range(n_samples):
        sample = int(amplitude * 32767 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate))
        frames += struct.pack("<h", sample)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def test_analyze_wav_pcm16_silence_and_tone():
    silence = _make_wav(duration_sec=1.0, amplitude=0.0)
    dur, peak, rms = analyze_wav_pcm16(silence)
    assert dur == pytest.approx(1.0, abs=0.01)
    assert peak == 0.0
    assert rms == 0.0

    tone = _make_wav(duration_sec=0.8, amplitude=0.5)
    dur_t, peak_t, rms_t = analyze_wav_pcm16(tone)
    assert dur_t == pytest.approx(0.8, abs=0.01)
    assert peak_t > 0.45
    assert rms_t > 0.25


def test_is_whisper_hallucination():
    assert is_whisper_hallucination("Altyazı M.K.", 0.3) is True
    assert is_whisper_hallucination("Altyazı", 0.1) is True
    assert is_whisper_hallucination("İzlediğiniz için teşekkürler.", 0.2) is True
    assert is_whisper_hallucination("He he he he he he.", 0.2) is True
    assert is_whisper_hallucination("frezeyi kaldır", 0.9) is True
    assert is_whisper_hallucination("frezeyi kaldır", 0.1) is False
    assert is_whisper_hallucination("X ekseninde 20 mm sağa git", 0.05) is False


def test_calibrated_logprob_to_confidence():
    assert _logprob_to_confidence(-0.65, 0.05) >= 0.68
    assert _logprob_to_confidence(-0.10, 0.01) >= 0.94
    assert _logprob_to_confidence(-2.0, 0.05) <= 0.35


def test_trim_wav_silence_trims_leading_and_trailing_silence():
    sample_rate = 16000
    lead = b"\x00\x00" * int(1.0 * sample_rate)
    tone_samples = bytearray()
    for i in range(int(0.6 * sample_rate)):
        val = int(0.45 * 32767 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate))
        tone_samples += struct.pack("<h", val)
    trail = b"\x00\x00" * int(1.4 * sample_rate)

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(lead + bytes(tone_samples) + trail)

    orig = buf.getvalue()
    trimmed = trim_wav_silence(orig, margin_sec=0.20)
    dur, peak, _rms = analyze_wav_pcm16(trimmed)
    assert 0.85 <= dur <= 1.20
    assert peak > 0.40


def test_whisper_blocks_silence_before_loading_model(monkeypatch: pytest.MonkeyPatch):
    stt = WhisperSTT(model_size="large-v3-turbo")

    def _must_not_load():
        raise AssertionError("_load_model sessiz kayıtta çağrılmamalıydı!")

    monkeypatch.setattr(stt, "_load_model", _must_not_load)
    silence = _make_wav(duration_sec=1.0, amplitude=0.0)
    with pytest.raises(STTError) as exc_info:
        stt.transcribe(silence)
    assert exc_info.value.status_code == 400
    assert "sessiz" in exc_info.value.message.lower()


def test_whisper_filters_altyazi_mk_and_accepts_valid_command(monkeypatch: pytest.MonkeyPatch):
    tone = _make_wav(duration_sec=1.0, amplitude=0.4)

    class _FakeModelHallucination:
        def transcribe(self, *args, **kwargs):
            seg = SimpleNamespace(text="Altyazı M.K.", avg_logprob=-0.35, no_speech_prob=0.25)
            return iter([seg]), None

    stt = WhisperSTT(model_size="large-v3-turbo")
    monkeypatch.setattr(stt, "_load_model", lambda: _FakeModelHallucination())
    with pytest.raises(STTError) as exc_info:
        stt.transcribe(tone)
    assert exc_info.value.status_code == 400

    class _FakeModelValid:
        def transcribe(self, *args, **kwargs):
            seg = SimpleNamespace(text="frezeyi kaldır", avg_logprob=-0.12, no_speech_prob=0.03)
            return iter([seg]), None

    monkeypatch.setattr(stt, "_load_model", lambda: _FakeModelValid())
    res = stt.transcribe(tone)
    assert res.text == "frezeyi kaldır"
    assert res.confidence > 0.85
