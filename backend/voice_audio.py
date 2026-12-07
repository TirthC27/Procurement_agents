"""Server-side audio and transcript quality checks for live negotiation turns.

Root causes found in the failed Deccan session (Dec 2026, live_audio, 17 supplier turns):
- Turns 4 and 9 were 65,580-byte uploads (about 2 s at 16 kHz, ~1 s of detected "speech"), i.e. near-silent or
  echo segments. SIE Whisper, conditioned with a long vocabulary prompt containing "Cable 01, 4 sq mm FRLS cable,
  CBL-4-FRLS", returned the prompt itself followed by "CBL-4-FRLS cable" repeated ~40 times.
- Turn 1 ("For the best price for 100 metres.") was the buyer's own synthesized question captured by the microphone:
  browser speechSynthesis is rendered by the operating system, outside Chrome's echo-canceller reference signal.

Nothing that fails these checks reaches the negotiation state. Silence and echo produce no reply at all; a
hallucinated transcript produces a clarification without changing any commercial field.
"""
import io
import math
import re
import struct
import wave
import zlib
from collections import Counter

FRAME_MS = 20
MIN_VOICED_MS = 220          # shorter voiced content is treated as silence/noise (no transcription request)
MIN_RMS_DBFS = -55.0         # whole-segment RMS below this is silence
MAX_CHARS_PER_VOICED_S = 32  # normal speech is 12-18 characters per second; far more means invented text


def wav_pcm(data):
    """(samples as ints, sample_rate, channels) for a PCM16 WAV, or None for other formats."""
    try:
        with wave.open(io.BytesIO(data), "rb") as reader:
            if reader.getsampwidth() != 2:
                return None
            rate, channels, frames = reader.getframerate(), reader.getnchannels(), reader.readframes(reader.getnframes())
    except (wave.Error, EOFError, struct.error):
        return None
    count = len(frames) // 2
    samples = struct.unpack(f"<{count}h", frames[:count * 2])
    if channels > 1:
        samples = samples[::channels]
    return samples, rate, channels


def audio_stats(data):
    """Duration, levels and voiced duration of a PCM16 WAV turn. Unknown formats return {"format": "other"}."""
    decoded = wav_pcm(data)
    if decoded is None:
        return {"format": "other"}
    samples, rate, channels = decoded
    if not samples or not rate:
        return {"format": "wav", "duration_ms": 0, "voiced_ms": 0, "rms_dbfs": -120.0, "peak_dbfs": -120.0,
                "sample_rate": rate, "channels": channels, "clipped_pct": 0.0}
    frame = max(1, rate * FRAME_MS // 1000)
    energies = []
    for start in range(0, len(samples) - frame + 1, frame):
        chunk = samples[start:start + frame]
        energies.append(math.sqrt(sum(value * value for value in chunk) / len(chunk)) / 32768)
    total = math.sqrt(sum(value * value for value in samples) / len(samples)) / 32768
    peak = max(abs(value) for value in samples) / 32768
    ordered = sorted(energies)
    floor = ordered[len(ordered) // 10] if ordered else 0.0      # 10th percentile = noise floor
    loudest = ordered[-1] if ordered else 0.0
    # A segment with no pause (dense speech, a tone) has a "floor" equal to the signal; cap by the loudest frame.
    threshold = max(0.006, min(floor * 3.0, loudest * 0.15))
    voiced_frames = [value for value in energies if value >= threshold]
    voiced = len(voiced_frames)
    clipped = sum(1 for value in samples if abs(value) >= 32700)
    # Speech energy rises and falls with syllables; fan hum, hiss and line noise stay flat. Coefficient of variation
    # of 100 ms energy windows over the voiced part (speech is typically above 0.5; stationary noise below 0.2).
    windows = [sum(energies[index:index + 5]) / 5 for index in range(0, max(0, len(energies) - 4), 5)
               if sum(energies[index:index + 5]) / 5 >= threshold]
    mean = sum(windows) / len(windows) if windows else 0.0
    modulation = (math.sqrt(sum((value - mean) ** 2 for value in windows) / len(windows)) / mean) if mean else 0.0

    def db(value):
        return round(20 * math.log10(value), 1) if value > 0 else -120.0

    return {"format": "wav", "duration_ms": round(len(samples) * 1000 / rate), "voiced_ms": voiced * FRAME_MS,
            "rms_dbfs": db(total), "peak_dbfs": db(peak), "noise_floor_dbfs": db(floor), "sample_rate": rate,
            "channels": channels, "clipped_pct": round(100 * clipped / len(samples), 3),
            "modulation": round(modulation, 3), "modulation_windows": len(windows)}


def audio_gate(stats):
    """None when the audio may be transcribed, else the reason it must not be (no model request is made)."""
    if stats.get("format") != "wav":
        return None
    if stats["duration_ms"] < 250:
        return "too_short"
    if stats["rms_dbfs"] < MIN_RMS_DBFS or stats["voiced_ms"] < MIN_VOICED_MS:
        return "silence"
    if stats.get("modulation_windows", 0) >= 6 and stats.get("modulation", 1.0) < 0.15:
        return "stationary_noise"
    return None


def concatenate(segments, gap_ms=600, lead_ms=1000):
    """One PCM16 mono WAV from supplier-turn WAVs (same rate), separated by short silences. None if none usable.

    Measured on the Hindi browser run: with no lead-in and 400 ms gaps SIE Whisper dropped the first turn of the
    long-form transcript; a 1 s lead-in and 600 ms gaps kept every turn (Hindi and both English runs)."""
    decoded = [wav_pcm(data) for data in segments]
    decoded = [row for row in decoded if row and row[0]]
    if not decoded:
        return None
    rate = decoded[0][1]
    out = [0] * (rate * lead_ms // 1000)
    for samples, sample_rate, _ in decoded:
        if sample_rate != rate:
            continue
        out.extend(samples)
        out.extend([0] * (rate * gap_ms // 1000))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(struct.pack(f"<{len(out)}h", *out))
    return buffer.getvalue()


# ------------------------------------------------------------------ transcript checks

STOP = set("the a an of for to is it its it's i we you your our and or in on at be this that what's what with "
           "please can could would will do does sir madam ji hai ka ki ke se".split())
SUPPLIER_MARKERS = re.compile(r"\b(?:yes|yeah|no|nope|ok|okay|haan|nahi|theek|sorry|actually|including|excluding|"
                              r"final|last|lowest)\b|हाँ|हां|नहीं|ठीक", re.I)
SILENCE_PHRASES = re.compile(r"^\s*(?:thank you\.?|thanks for watching!?|you|bye\.?|\.+|subtitles by.*|"
                             r"please subscribe.*)\s*$", re.I)
CODE = re.compile(r"\b[A-Z]{2,5}-\d{1,3}-[A-Z]{2,6}\b", re.I)


CANONICAL = {"meters": "metre", "metres": "metre", "meter": "metre", "mtr": "metre", "rs": "rupees", "rupee": "rupees",
             "what's": "what", "whats": "what", "it's": "it", "its": "it"}


def words(text):
    """Folded words; Whisper's US spellings ("meters") are mapped to the buyer's ("metres") for echo matching."""
    out = []
    for word in re.split(r"[^\w\u0900-\u097F']+", (text or "").casefold()):
        word = word.strip("'")
        if word:
            out.append(CANONICAL.get(word, word))
    return out


def content_words(text):
    return [word for word in words(text) if word not in STOP]


def repetition(text):
    """Reason string when the transcript loops (a known Whisper failure), else None."""
    tokens = words(text)
    for size in (1, 2, 3, 4, 5):
        for start in range(0, max(0, len(tokens) - size * 3 + 1)):
            phrase = tokens[start:start + size]
            if size == 1 and len(phrase[0]) < 3:
                continue
            if phrase == tokens[start + size:start + 2 * size] == tokens[start + 2 * size:start + 3 * size]:
                return f"phrase repeated: '{' '.join(phrase)}'"
    if len(tokens) >= 8:
        word, count = Counter(tokens).most_common(1)[0]
        if count / len(tokens) > 0.4:
            return f"word '{word}' is {round(100 * count / len(tokens))}% of the transcript"
    if len(text) >= 60:
        ratio = len(text.encode("utf-8")) / max(1, len(zlib.compress(text.encode("utf-8"))))
        if ratio > 2.6:
            return f"compression ratio {ratio:.1f} (looping text)"
    if len(CODE.findall(text)) >= 2:
        return "catalogue codes repeated"
    if re.search(r"(\d)\1{9,}|(?:,000){4,}", text):
        return "runaway digits"
    return None


def prompt_echo(text, prompt):
    """True when most of the transcript is copied from the vocabulary prompt (prompt regurgitation)."""
    if not prompt:
        return False
    said, source = content_words(text), set(content_words(prompt))
    if len(said) < 4:
        return False
    return sum(1 for word in said if word in source) / len(said) >= 0.75


def buyer_echo(text, buyer_texts):
    """(True, overlap) when the 'supplier' transcript is the buyer's own recent speech picked up by the microphone."""
    said = content_words(text)
    if len(said) < 3 or SUPPLIER_MARKERS.search(text or ""):
        return False, 0.0
    best = 0.0
    for buyer in buyer_texts:
        source = set(content_words(buyer))
        if not source:
            continue
        if any(word.isdigit() and word not in source for word in said):
            continue  # a figure the buyer never said is supplier content
        best = max(best, sum(1 for word in said if word in source) / len(said))
    return best >= 0.8, round(best, 2)


def transcript_check(text, stats=None, prompt=None, buyer_texts=()):
    """{"valid": bool, "action": "use" | "ignore" | "clarify", "reason": str | None} for one turn transcript."""
    stats = stats or {}
    clean = (text or "").strip()
    if not clean or not re.search(r"[\w\u0900-\u097F]", clean):
        return {"valid": False, "action": "ignore", "reason": "empty transcript"}
    voiced_s = (stats.get("voiced_ms") or 0) / 1000
    if SILENCE_PHRASES.match(clean):
        # Whisper's stock outputs for silence/noise ("Thank you.", "you"). They carry no commercial content, so
        # ignoring a genuine closing "thank you" is harmless; answering noise is not.
        return {"valid": False, "action": "ignore", "reason": "stock phrase Whisper produces for silence or noise"}
    echo, overlap = buyer_echo(clean, buyer_texts)
    if echo:
        return {"valid": False, "action": "ignore", "reason": f"buyer speech echo ({int(overlap * 100)}% word overlap)"}
    looped = repetition(clean)
    if looped:
        return {"valid": False, "action": "clarify", "reason": f"repetitive transcript: {looped}"}
    if prompt_echo(clean, prompt):
        return {"valid": False, "action": "clarify", "reason": "transcript copies the vocabulary prompt"}
    if voiced_s and len(clean) > 40 and len(clean) / max(voiced_s, 0.3) > MAX_CHARS_PER_VOICED_S:
        return {"valid": False, "action": "clarify",
                "reason": f"{len(clean)} characters for {voiced_s:.1f} s of speech (implausibly long)"}
    return {"valid": True, "action": "use", "reason": None}
