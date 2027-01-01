"""Hybrid local voice I/O: sounddevice mic capture, Vosk offline wake-word, STT, and SAPI5 TTS."""

from __future__ import annotations

import array
import json
import logging
import math
import queue
import re
import statistics
import threading
import time
from typing import Optional, Tuple

from .config import AtlasConfig

logger = logging.getLogger("atlas.speech")


def match_wake_word(text: str, wake_words: list[str]) -> Tuple[bool, str]:
    """Return (matched, trailing_command) if text contains any configured wake word."""
    cleaned = (text or "").strip()
    if not cleaned:
        return False, ""
    low = cleaned.lower()
    for ww in sorted(wake_words, key=len, reverse=True):
        pattern = r"(?:^|\b)" + re.escape(ww.lower()) + r"\b[\s,.:;-]*(.*)$"
        m = re.search(pattern, low)
        if m:
            # Slice trailing command from original-case text using match start of group(1)
            start = m.start(1)
            return True, cleaned[start:].strip()
    return False, ""


def expand_wake_words(wake_words: list[str]) -> list[str]:
    """Expand wake words with common Vosk small-model phonetic variants."""
    expanded = [w.strip().lower() for w in wake_words if w.strip()]
    atlas_variants = [
        "hey at last",
        "hay atlas",
        "a atlas",
        "hey at less",
        "hey alice",
        "hi atlas",
        "okay atlas",
        "ok atlas",
    ]
    argon_variants = [
        "hey are gone",
        "hay argon",
        "hi argon",
        "okay argon",
        "ok argon",
        "hey oregon",
        "hey argan",
        "hey our gun",
    ]
    if any("atlas" in w for w in expanded):
        for v in atlas_variants:
            if v not in expanded:
                expanded.append(v)
    if any("argon" in w for w in expanded):
        for v in argon_variants:
            if v not in expanded:
                expanded.append(v)
    return expanded


class SpeechEngine:
    """Thread-safe local speech-to-text, wake-word detection, and TTS playback."""

    def __init__(
        self,
        config: AtlasConfig,
        on_level: Optional[callable] = None,
        on_speaking_change: Optional[callable] = None,
    ) -> None:
        self.config = config
        self._sample_rate = config.sample_rate
        self._block_ms = 100
        self._block_samples = int(self._sample_rate * self._block_ms / 1000)
        self._on_level = on_level
        self._on_speaking_change = on_speaking_change
        self._last_level_emit = 0.0
        self._tts_enabled = bool(config.tts_enabled)

        self._audio_q: queue.Queue[bytes] = queue.Queue()
        self._stream = None
        self._running = False
        self._muted_for_tts = threading.Event()
        self._noise_floor = config.energy_threshold

        # Optional Vosk offline recognizer
        self._vosk_model = None
        self._vosk_rec = None
        self._init_vosk()

        # Optional SpeechRecognition cloud fallback (no PyAudio needed!)
        self._sr = None
        self._sr_recognizer = None
        try:
            import speech_recognition as sr  # type: ignore

            self._sr = sr
            self._sr_recognizer = sr.Recognizer()
        except ImportError:
            logger.warning("SpeechRecognition not installed; cloud STT fallback disabled.")

        # Dedicated TTS worker thread (Windows SAPI.SpVoice must stay on a CoInitialized thread)
        self._tts_q: queue.Queue[Optional[str]] = queue.Queue()
        self._tts_speaking = threading.Event()
        self._tts_thread: Optional[threading.Thread] = threading.Thread(target=self._tts_worker, daemon=True)
        self._tts_thread.start()

    def set_tts_enabled(self, enabled: bool) -> None:
        self._tts_enabled = bool(enabled)

    @property
    def tts_enabled(self) -> bool:
        return self._tts_enabled

    def _build_vosk_wake_recognizer(self):
        from vosk import KaldiRecognizer  # type: ignore

        grammar_phrases = expand_wake_words(self.config.wake_words)
        # Adding [unk] keeps Vosk strictly focused on wake phrases instead of random dictionary words.
        grammar = json.dumps(grammar_phrases + ["[unk]"])
        try:
            return KaldiRecognizer(self._vosk_model, self._sample_rate, grammar)
        except Exception as exc:
            logger.debug("Grammar mode unavailable (%s), using open Vosk recognizer.", exc)
            return KaldiRecognizer(self._vosk_model, self._sample_rate)

    def _init_vosk(self) -> None:
        if not self.config.vosk_model_path:
            return
        try:
            from vosk import Model, SetLogLevel  # type: ignore

            SetLogLevel(-1)
            self._vosk_model = Model(self.config.vosk_model_path)
            if self.config.stt_engine == "google":
                self._vosk_rec = None
                logger.info(
                    "Wake detection: energy-gated Google Speech (%s) with offline Vosk backup.",
                    self.config.language,
                )
            else:
                self._vosk_rec = self._build_vosk_wake_recognizer()
                logger.info(
                    "Loaded offline Vosk model from %s (grammar wake words=%s)",
                    self.config.vosk_model_path,
                    self.config.wake_words,
                )
        except Exception as exc:
            logger.warning("Could not load Vosk model (%s). Using energy-gated SpeechRecognition.", exc)
            self._vosk_model = None
            self._vosk_rec = None

    def reload_wake_words(self) -> None:
        """Rebuild the Vosk wake-word grammar recognizer after renaming the assistant."""
        if self._vosk_model is not None and self.config.stt_engine != "google":
            try:
                self._vosk_rec = self._build_vosk_wake_recognizer()
                logger.info("Reloaded Vosk wake-word grammar: %s", self.config.wake_words)
            except Exception as exc:
                logger.warning("Could not reload Vosk wake grammar: %s", exc)

    @property
    def has_offline_wake_word(self) -> bool:
        return self._vosk_rec is not None

    # ── Audio stream ─────────────────────────────────────────────────────────
    def start_mic(self) -> None:
        if self._running:
            return
        import sounddevice as sd  # type: ignore

        def _callback(indata, _frames, _time_info, status):
            if status:
                logger.debug("Audio status: %s", status)
            if self._muted_for_tts.is_set():
                if self._on_level:
                    now = time.monotonic()
                    if now - self._last_level_emit >= 0.08:
                        self._last_level_emit = now
                        self._on_level(0.0)
                return
            raw = bytes(indata)
            self._audio_q.put(raw)
            if self._on_level:
                now = time.monotonic()
                if now - self._last_level_emit >= 0.08:
                    self._last_level_emit = now
                    rms = self._chunk_rms(raw)
                    # Normalize ~0.0..0.06 RMS into crisp 0.0..1.0 meter range
                    self._on_level(min(1.0, rms / 0.06))

        try:
            dev_info = sd.query_devices(kind="input")
            logger.info("Using microphone: %s", dev_info.get("name", "default"))
        except Exception:
            pass

        self._stream = sd.RawInputStream(
            samplerate=self._sample_rate,
            blocksize=self._block_samples,
            dtype="int16",
            channels=1,
            callback=_callback,
        )
        self._stream.start()
        self._running = True
        self.calibrate_noise_floor(seconds=0.7)

    def stop_mic(self) -> None:
        self._running = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        self.drain_queue()

    def drain_queue(self) -> None:
        while not self._audio_q.empty():
            try:
                self._audio_q.get_nowait()
            except queue.Empty:
                break

    def calibrate_noise_floor(self, seconds: float = 0.7) -> None:
        """Sample ambient room noise briefly to set an adaptive RMS speech threshold."""
        energies = []
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                chunk = self._audio_q.get(timeout=0.15)
                energies.append(self._chunk_rms(chunk))
            except queue.Empty:
                continue
        if energies:
            ambient = float(statistics.median(energies))
            self._noise_floor = max(self.config.energy_threshold, ambient * 2.8, 0.005)
            logger.info("Calibrated mic ambient=%.4f threshold=%.4f", ambient, self._noise_floor)

    @staticmethod
    def _chunk_rms(pcm16_bytes: bytes) -> float:
        if not pcm16_bytes or len(pcm16_bytes) < 2:
            return 0.0
        usable = pcm16_bytes[: len(pcm16_bytes) - (len(pcm16_bytes) % 2)]
        samples = array.array("h")
        samples.frombytes(usable)
        if not samples:
            return 0.0
        mean_sq = sum(s * s for s in samples) / len(samples)
        return math.sqrt(mean_sq) / 32768.0

    # ── Wake word detection ──────────────────────────────────────────────────
    def listen_for_wake_word(
        self,
        stop_event: threading.Event,
        interrupt_event: Optional[threading.Event] = None,
    ) -> Optional[str]:
        """Block until a wake word is heard or interrupt_event is set."""
        if self._vosk_rec is not None:
            return self._listen_wake_vosk(stop_event, interrupt_event)
        return self._listen_wake_fallback(stop_event, interrupt_event)

    def _listen_wake_vosk(
        self,
        stop_event: threading.Event,
        interrupt_event: Optional[threading.Event] = None,
    ) -> Optional[str]:
        wake_list = expand_wake_words(self.config.wake_words)
        self._vosk_rec.Reset()
        while not stop_event.is_set():
            if interrupt_event is not None and interrupt_event.is_set():
                return None
            if self._tts_speaking.is_set():
                time.sleep(0.05)
                continue
            try:
                chunk = self._audio_q.get(timeout=0.1)
            except queue.Empty:
                continue

            if self._vosk_rec.AcceptWaveform(chunk):
                res = json.loads(self._vosk_rec.Result() or "{}")
                text = (res.get("text") or "").strip()
                if text and text != "[unk]":
                    logger.info("Wake-listener heard: %s", text)
                matched, trailing = match_wake_word(text, wake_list)
                if matched:
                    logger.info("Wake word matched in: %s", text)
                    self._vosk_rec.Reset()
                    return trailing
            else:
                partial = (json.loads(self._vosk_rec.PartialResult() or "{}").get("partial") or "").strip()
                matched, _ = match_wake_word(partial, wake_list)
                if matched:
                    logger.info("Wake word matched (partial): %s", partial)
                    # Wait briefly for any trailing command spoken right after "Hey Argon..."
                    time.sleep(0.35)
                    extra_pcm = self.record_utterance(
                        stop_event, wait_timeout=1.2, max_seconds=self.config.max_command_seconds
                    )
                    self._vosk_rec.Reset()
                    if extra_pcm:
                        return self.transcribe(extra_pcm)
                    return ""
        return None

    def _listen_wake_fallback(
        self,
        stop_event: threading.Event,
        interrupt_event: Optional[threading.Event] = None,
    ) -> Optional[str]:
        """Energy-gated fallback wake word detector when Vosk model isn't downloaded yet."""
        wake_list = expand_wake_words(self.config.wake_words)
        while not stop_event.is_set():
            if interrupt_event is not None and interrupt_event.is_set():
                return None
            if self._tts_speaking.is_set():
                time.sleep(0.05)
                continue
            pcm = self.record_utterance(stop_event, wait_timeout=0.4, max_seconds=5.0)
            if not pcm:
                continue
            text = self.transcribe(pcm)
            if not text:
                continue
            logger.info("Wake-listener heard: %s", text)
            matched, trailing = match_wake_word(text, wake_list)
            if matched:
                logger.info("Wake word matched in: %s", text)
                return trailing
        return None

    # ── Utterance recording & transcription ──────────────────────────────────
    def record_utterance(
        self,
        stop_event: threading.Event,
        wait_timeout: float = 6.0,
        max_seconds: Optional[float] = None,
    ) -> Optional[bytes]:
        """Record a single spoken phrase using RMS silence detection."""
        max_sec = max_seconds or self.config.max_command_seconds
        pre_roll: list[bytes] = []
        pre_roll_max = 4  # keep ~400ms before speech trigger
        frames: list[bytes] = []

        started = False
        silence_blocks = 0
        max_silence_blocks = max(3, int(self.config.silence_seconds * 1000 / self._block_ms))
        wait_deadline = time.monotonic() + wait_timeout
        record_deadline = 0.0

        while not stop_event.is_set():
            if self._tts_speaking.is_set():
                time.sleep(0.05)
                continue
            try:
                chunk = self._audio_q.get(timeout=0.15)
            except queue.Empty:
                if not started and time.monotonic() >= wait_deadline:
                    return None
                continue

            rms = self._chunk_rms(chunk)
            if not started:
                pre_roll.append(chunk)
                if len(pre_roll) > pre_roll_max:
                    pre_roll.pop(0)
                if rms >= self._noise_floor:
                    started = True
                    frames.extend(pre_roll)
                    frames.append(chunk)
                    silence_blocks = 0
                    record_deadline = time.monotonic() + max_sec
                elif time.monotonic() >= wait_deadline:
                    return None
            else:
                frames.append(chunk)
                if rms < self._noise_floor * 0.85:
                    silence_blocks += 1
                    if silence_blocks >= max_silence_blocks:
                        break
                else:
                    silence_blocks = 0
                if time.monotonic() >= record_deadline:
                    break

        if not frames or len(frames) < 3:
            return None
        return b"".join(frames)

    def transcribe(self, pcm16_bytes: bytes) -> str:
        """Transcribe raw 16kHz mono PCM16 bytes using Google Speech (primary for accuracy) or Vosk."""
        if not pcm16_bytes:
            return ""

        # Prefer Vosk strictly if user chose stt_engine == "vosk"
        if self.config.stt_engine == "vosk" and self._vosk_model is not None:
            return self._transcribe_vosk(pcm16_bytes)

        # In auto/google mode, use Google Speech for high command accuracy, falling back to Vosk offline
        if self._sr is not None and self._sr_recognizer is not None:
            try:
                audio = self._sr.AudioData(pcm16_bytes, self._sample_rate, 2)
                text = self._sr_recognizer.recognize_google(audio, language=self.config.language)
                return (text or "").strip()
            except Exception as exc:
                logger.debug("Google STT failed or unintelligible: %s", exc)

        if self._vosk_model is not None:
            return self._transcribe_vosk(pcm16_bytes)

        return ""

    def _transcribe_vosk(self, pcm16_bytes: bytes) -> str:
        try:
            from vosk import KaldiRecognizer  # type: ignore

            rec = KaldiRecognizer(self._vosk_model, self._sample_rate)
            rec.AcceptWaveform(pcm16_bytes)
            res = json.loads(rec.FinalResult() or "{}")
            return (res.get("text") or "").strip()
        except Exception as exc:
            logger.debug("Vosk transcription failed: %s", exc)
            return ""

    # ── TTS ──────────────────────────────────────────────────────────────────
    def speak(self, text: str, block: bool = False, force: bool = False) -> None:
        """Speak text aloud reliably on Windows (SAPI.SpVoice) while pausing the mic to prevent echo."""
        clean = (text or "").strip()
        if not clean or (not self._tts_enabled and not force):
            return
        # Strip markdown bullets/backticks for natural speech
        clean = re.sub(r"[*_`#]+", "", clean)
        clean = re.sub(r"\s+", " ", clean).strip()
        if len(clean) > 450:
            clean = clean[:450] + "..."
        self._tts_q.put(clean)
        if block:
            deadline = time.monotonic() + max(4.0, len(clean) * 0.12)
            time.sleep(0.08)
            while (self._tts_speaking.is_set() or not self._tts_q.empty()) and time.monotonic() < deadline:
                time.sleep(0.05)

    def _speak_windows_sapi(self, text: str) -> bool:
        """Use native Windows SAPI.SpVoice COM API directly (never hangs after first utterance)."""
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore

        speaker = win32com.client.Dispatch("SAPI.SpVoice")
        # Map WPM (~120..260) into SAPI Rate (-3..+3)
        rate = max(-10, min(10, round((self.config.tts_rate - 170) / 25)))
        speaker.Rate = int(rate)
        speaker.Volume = max(0, min(100, int(self.config.tts_volume * 100)))
        speaker.Speak(text, 0)
        return True

    def _speak_powershell(self, text: str) -> bool:
        """Fallback Windows TTS via System.Speech.Synthesis in PowerShell."""
        import subprocess

        escaped = text.replace("'", "''")
        ps = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.Volume = {max(0, min(100, int(self.config.tts_volume * 100)))}; "
            f"$s.Speak('{escaped}')"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
            capture_output=True,
            timeout=25,
        )
        return proc.returncode == 0

    def _tts_worker(self) -> None:
        import platform

        is_win = platform.system() == "Windows"
        co_inited = False
        if is_win:
            try:
                import pythoncom  # type: ignore

                pythoncom.CoInitialize()
                co_inited = True
            except Exception as exc:
                logger.debug("CoInitialize unavailable: %s", exc)

        pyttsx3_engine = None
        if not is_win:
            try:
                import pyttsx3  # type: ignore

                pyttsx3_engine = pyttsx3.init()
                pyttsx3_engine.setProperty("rate", self.config.tts_rate)
                pyttsx3_engine.setProperty("volume", self.config.tts_volume)
            except Exception as exc:
                logger.warning("TTS unavailable (%s). Continuing in HUD mode.", exc)

        try:
            while True:
                text = self._tts_q.get()
                if text is None:
                    break
                logger.info("Speaking: %s", text)
                self._tts_speaking.set()
                self._muted_for_tts.set()
                if self._on_speaking_change:
                    self._on_speaking_change(True, text)
                spoke = False
                try:
                    if is_win:
                        try:
                            spoke = self._speak_windows_sapi(text)
                        except Exception as exc:
                            logger.warning("SAPI.SpVoice failed (%s); trying PowerShell TTS fallback.", exc)
                            try:
                                spoke = self._speak_powershell(text)
                            except Exception as ps_exc:
                                logger.warning("PowerShell TTS fallback failed: %s", ps_exc)
                    if not spoke and pyttsx3_engine is not None:
                        pyttsx3_engine.say(text)
                        pyttsx3_engine.runAndWait()
                        spoke = True
                    if not spoke:
                        logger.warning("TTS could not speak utterance: %s", text)
                except Exception as exc:
                    logger.warning("TTS speak error: %s", exc)
                finally:
                    # Brief cooldown so trailing speaker echo isn't re-captured
                    time.sleep(0.26)
                    self.drain_queue()
                    self._muted_for_tts.clear()
                    self._tts_speaking.clear()
                    if self._on_speaking_change:
                        self._on_speaking_change(False, text)
        finally:
            if co_inited:
                try:
                    import pythoncom  # type: ignore

                    pythoncom.CoUninitialize()
                except Exception:
                    pass

    def play_chime(self, kind: str = "wake") -> None:
        """Play a tiny non-intrusive Windows beep when waking or completing."""
        try:
            import winsound  # type: ignore

            if kind == "wake":
                winsound.Beep(880, 70)
            elif kind == "confirm":
                winsound.Beep(620, 90)
                winsound.Beep(820, 90)
            elif kind == "cancel":
                winsound.Beep(420, 120)
        except Exception:
            pass

    def close(self) -> None:
        self.stop_mic()
        if self._tts_thread is not None:
            self._tts_q.put(None)
