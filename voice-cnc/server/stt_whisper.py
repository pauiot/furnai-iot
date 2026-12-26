"""Kendi Hetzner sunucusunda çalışan self-hosted faster-whisper Türkçe STT motoru."""

from __future__ import annotations

from array import array
import importlib.util
import io
import logging
import math
import os
import re
import tempfile
import threading
import time
import wave
from dataclasses import dataclass

from server.config import settings


logger = logging.getLogger("cnc_server.stt_whisper")

CNC_TURKISH_PROMPT = "CNC terimleri: freze, spindle, bıçak, milimetre, santimetre."

_HALLUCINATION_EXACT = {
    "altyazi m k",
    "altyazi mk",
    "altyazi",
    "izlediginiz icin tesekkurler",
    "izlediginiz icin tesekkur ederim",
    "abone olmayi unutmayin",
    "tesekkurler",
    "muzik",
    "alkis",
}


class STTError(Exception):
    """STT işlemi sırasında oluşan kullanıcı dostu hata."""

    def __init__(self, message: str, status_code: int = 503) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass
class STTResult:
    """Transkripsiyon ve akustik güven skoru sonucu."""

    text: str
    confidence: float
    backend: str
    duration_ms: int


def _logprob_to_confidence(avg_logprob: float | None, no_speech_prob: float | None = None) -> float:
    if avg_logprob is None:
        conf = 0.85
    else:
        # Kalibrasyon: temiz 1-2 kelimelik Whisper çıktıları (avg_logprob ~ -0.65) ~0.70 alır
        conf = math.exp(max(-4.0, min(0.0, float(avg_logprob))) * 0.55)
    if no_speech_prob is not None and no_speech_prob > 0.6:
        conf *= max(0.2, 1.0 - float(no_speech_prob))
    return round(max(0.0, min(1.0, conf)), 4)


def _norm_for_hallucination(text: str) -> str:
    lowered = text.replace("İ", "i").replace("I", "ı").lower()
    folded = lowered.translate(
        str.maketrans({"ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u"})
    )
    folded = re.sub(r"[^a-z0-9\s]", " ", folded)
    return re.sub(r"\s+", " ", folded).strip()


def is_whisper_hallucination(text: str, avg_no_speech_prob: float) -> bool:
    """Sessizlik veya gürültüde Whisper'ın ürettiği tipik Türkçe halüsinasyonları yakalar."""
    if avg_no_speech_prob >= 0.75:
        return True
    cleaned = _norm_for_hallucination(text)
    if not cleaned:
        return True
    if cleaned in _HALLUCINATION_EXACT:
        return True
    if cleaned.startswith("altyazi "):
        return True
    tokens = cleaned.split()
    if len(tokens) >= 3 and len(set(tokens)) == 1 and len(tokens[0]) <= 2:
        return True
    return False


def trim_wav_silence(wav_bytes: bytes, margin_sec: float = 0.20) -> bytes:
    """16-bit PCM WAV kaydının başındaki ve sonundaki ölü sessizliği güvenli payla kırpar."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            if wf.getsampwidth() != 2:
                return wav_bytes
            channels = wf.getnchannels()
            sample_rate = wf.getframerate()
            n_frames = wf.getnframes()
            if channels <= 0 or sample_rate <= 0 or n_frames <= 0:
                return wav_bytes
            raw = wf.readframes(n_frames)
    except (wave.Error, EOFError):
        return wav_bytes

    samples = array("h")
    usable = len(raw) - (len(raw) % 2)
    samples.frombytes(raw[:usable])
    if not samples:
        return wav_bytes

    overall_peak = max((abs(s) for s in samples), default=0) / 32768.0
    if overall_peak < 0.004:
        return wav_bytes

    threshold = max(0.015, overall_peak * 0.08)
    chunk_frames = max(1, int(sample_rate * 0.02))  # 20 ms
    chunk_samples = chunk_frames * channels
    num_chunks = (len(samples) + chunk_samples - 1) // chunk_samples

    first_active: int | None = None
    last_active: int | None = None
    for idx in range(num_chunks):
        start_s = idx * chunk_samples
        end_s = min(len(samples), start_s + chunk_samples)
        chunk_peak = max((abs(s) for s in samples[start_s:end_s]), default=0) / 32768.0
        if chunk_peak >= threshold:
            if first_active is None:
                first_active = idx
            last_active = idx

    if first_active is None or last_active is None:
        return wav_bytes

    margin_frames = int(sample_rate * margin_sec)
    start_frame = max(0, first_active * chunk_frames - margin_frames)
    end_frame = min(n_frames, (last_active + 1) * chunk_frames + margin_frames)
    if start_frame == 0 and end_frame >= n_frames:
        return wav_bytes

    trimmed_raw = samples[start_frame * channels : end_frame * channels].tobytes()
    out_buf = io.BytesIO()
    with wave.open(out_buf, "wb") as out_wf:
        out_wf.setnchannels(channels)
        out_wf.setsampwidth(2)
        out_wf.setframerate(sample_rate)
        out_wf.writeframes(trimmed_raw)
    return out_buf.getvalue()


def analyze_wav_pcm16(wav_bytes: bytes) -> tuple[float, float, float] | None:
    """16-bit PCM WAV verisinden (süre_sn, tepe_0_1, rms_0_1) döndürür."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            if wf.getsampwidth() != 2:
                return None
            sample_rate = wf.getframerate()
            channels = wf.getnchannels()
            n_frames = wf.getnframes()
            if sample_rate <= 0 or channels <= 0 or n_frames <= 0:
                return (0.0, 0.0, 0.0)
            raw = wf.readframes(n_frames)
    except (wave.Error, EOFError):
        return None

    samples = array("h")
    usable = len(raw) - (len(raw) % 2)
    samples.frombytes(raw[:usable])
    if not samples:
        return (0.0, 0.0, 0.0)

    peak = 0
    sum_sq = 0.0
    for s in samples:
        val = abs(s)
        if val > peak:
            peak = val
        sum_sq += s * s

    duration_sec = n_frames / float(sample_rate)
    peak_norm = peak / 32768.0
    rms_norm = math.sqrt(sum_sq / len(samples)) / 32768.0
    return (round(duration_sec, 3), round(peak_norm, 4), round(rms_norm, 4))


class WhisperSTT:
    """Tamamen sunucu üzerinde çalışan, dış API kullanmayan faster-whisper motoru."""

    def __init__(
        self,
        *,
        model_size: str | None = None,
        device: str | None = None,
        compute_type: str | None = None,
        beam_size: int | None = None,
        vad_filter: bool | None = None,
        cpu_threads: int | None = None,
        initial_prompt: str | None = None,
    ) -> None:
        self.model_size = settings.whisper_model_size if model_size is None else model_size
        self.device = settings.whisper_device if device is None else device
        self.compute_type = settings.whisper_compute_type if compute_type is None else compute_type
        self.beam_size = settings.whisper_beam_size if beam_size is None else beam_size
        self.vad_filter = settings.whisper_vad_filter if vad_filter is None else vad_filter
        self.cpu_threads = settings.whisper_cpu_threads if cpu_threads is None else cpu_threads
        raw_prompt = settings.whisper_initial_prompt if initial_prompt is None else initial_prompt
        self.initial_prompt = raw_prompt.strip() or None
        self._lock = threading.Lock()
        self._model = None

    @staticmethod
    def is_available() -> bool:
        return importlib.util.find_spec("faster_whisper") is not None

    def get_info(self) -> dict:
        return {
            "hazir": self.is_available(),
            "yuklu": self._model is not None,
            "model": self.model_size,
            "device": self.device,
            "compute_type": self.compute_type,
            "vad_filter": self.vad_filter,
        }

    def _load_model(self):
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is not None:
                return self._model
            if not self.is_available():
                raise STTError(
                    "faster-whisper kurulu değil. 'pip install -r server/requirements.txt' çalıştırın.",
                    status_code=503,
                )
            from faster_whisper import WhisperModel  # lazy import
            from faster_whisper.feature_extractor import FeatureExtractor

            kwargs: dict = {
                "device": self.device,
                "compute_type": self.compute_type,
            }
            if self.cpu_threads > 0:
                kwargs["cpu_threads"] = self.cpu_threads
            model = WhisperModel(self.model_size, **kwargs)
            expected_mels = int(getattr(model.model, "n_mels", 0) or 0)
            current_mels = int(model.feature_extractor.mel_filters.shape[0])
            if expected_mels > 0 and current_mels != expected_mels:
                logger.info(
                    "FeatureExtractor mel sayısı düzeltiliyor: %d -> %d (%s)",
                    current_mels,
                    expected_mels,
                    self.model_size,
                )
                model.feature_extractor = FeatureExtractor(feature_size=expected_mels)
            self._model = model
            return self._model

    def transcribe(self, wav_bytes: bytes) -> STTResult:
        if not wav_bytes:
            raise STTError("Ses verisi boş geldi.", status_code=400)

        # Sessiz/boş mikrofon kaydını Whisper'a hiç göndermeden yakala
        audio_stats = analyze_wav_pcm16(wav_bytes)
        if audio_stats is not None:
            duration_sec, peak_norm, rms_norm = audio_stats
            logger.info(
                "Gelen WAV analizi: süre=%.2fs, peak=%.4f, rms=%.4f, boyut=%d B",
                duration_sec,
                peak_norm,
                rms_norm,
                len(wav_bytes),
            )
            if duration_sec < 0.15 or peak_norm < 0.004:
                raise STTError(
                    "Mikrofondan ses gelmedi (sessiz kayıt). Arayüzden doğru mikrofonu seçip tekrar deneyin.",
                    status_code=400,
                )

        trimmed_bytes = trim_wav_silence(wav_bytes)
        t0 = time.perf_counter()
        model = self._load_model()
        with self._lock:
            tmp_path: str | None = None
            try:
                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                    tmp.write(trimmed_bytes)
                    tmp_path = tmp.name

                segments_gen, _info = model.transcribe(
                    tmp_path,
                    language="tr",
                    beam_size=self.beam_size,
                    vad_filter=self.vad_filter,
                    condition_on_previous_text=False,
                    initial_prompt=self.initial_prompt,
                )
                segments = list(segments_gen)
            except STTError:
                raise
            except Exception as exc:
                raise STTError(f"Sunucu Whisper transkripsiyon hatası: {exc}", status_code=500) from exc
            finally:
                if tmp_path and os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass

        duration_ms = int((time.perf_counter() - t0) * 1000)

        valid_segments = [
            seg
            for seg in segments
            if (getattr(seg, "text", None) or "").strip()
            and float(getattr(seg, "no_speech_prob", 0.0) or 0.0) <= 0.78
        ]
        texts = [seg.text.strip() for seg in valid_segments]
        full_text = " ".join(texts).strip()

        no_speech_probs = [float(getattr(seg, "no_speech_prob", 0.0) or 0.0) for seg in valid_segments]
        avg_no_speech = sum(no_speech_probs) / len(no_speech_probs) if no_speech_probs else 1.0

        if not full_text or is_whisper_hallucination(full_text, avg_no_speech):
            raise STTError(
                "Konuşma net algılanamadı (sessizlik veya gürültü). Doğru mikrofonu seçip biraz daha yüksek ve net konuşun.",
                status_code=400,
            )

        confs = [
            _logprob_to_confidence(getattr(seg, "avg_logprob", None), getattr(seg, "no_speech_prob", None))
            for seg in valid_segments
        ]
        avg_conf = round(sum(confs) / len(confs), 4) if confs else 0.85
        short_model = self.model_size.split("/")[-1]
        return STTResult(
            text=full_text,
            confidence=avg_conf,
            backend=f"faster-whisper ({short_model})",
            duration_ms=duration_ms,
        )
