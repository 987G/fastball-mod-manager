"""The sound worker: SADPCM decoding and encoding for the SOUNDS screen (numpy, under the setup's Python).

app/sounds.py runs it below normal priority, one job at a time per sound:

    <python> -I -X utf8 -c <procs.BOOT> soundworker.py <job.json>

Jobs:
  {"job": "wav", "source": a file, "offset": where its XVAG starts (0 for a stream file), "out": a .wav}
      the SADPCM XVAG decoded to a 16-bit PCM WAV with its own channels and rate (cut to its sample count).
  {"job": "replace", "original": a file, "offset": where its XVAG starts, "wav": the player's WAV, "out": a .xvag}
      the WAV made into a new XVAG for the original: resampled to its rate, matched to its channel count (fewer
      channels are repeated in turn, so stereo fills front and back; more are averaged in turn), encoded as SADPCM,
      every other chunk of the original kept (audio/xvag.build).
  {"job": "bankpcm", "wav": the player's WAV, "channels": n, "out": a .wav}
      the WAV as a sound bank takes it: 16-bit PCM at 48000 Hz with n channels (matched as above), at most 60 s.
Each output is written beside itself first and put in place when whole. While it works it prints "progress d t" (and "encoding d of t" per chunk while encoding);
last it prints one JSON line: {"ok": true, ...} (exit 0) or {"ok": false, "error": "<one plain sentence>"} (exit 1).
"""
import json
import os
import sys
from pathlib import Path

if __package__:
    from .audio import wav, xvag
else:                       # run as a script through procs.BOOT: app/ is first on sys.path
    from audio import wav, xvag

MAX_SECONDS = 15 * 60       # the longest WAV a replacement takes
BROKEN = "That WAV holds broken samples, so it can't be used."
NOT_SADPCM = "This sound is not in SADPCM, so the manager's own decoder can't play it."


class SoundError(Exception):
    """One plain sentence for the player."""


def _say(line):
    print(line, flush=True)


def _answer(result):
    print(json.dumps(result), flush=True)
    return 0 if result.get("ok") else 1


def _atomic_wav(path: Path, rate, channels, frames: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    wav.write16(part, rate, channels, frames)
    os.replace(part, path)


def decode_job(job) -> dict:
    import numpy as np
    if __package__:
        from .audio import sadpcm
    else:
        from audio import sadpcm
    offset = int(job.get("offset") or 0)
    with open(job["source"], "rb") as f:
        x = xvag.read_from(f, offset)
        if x.codec != xvag.SADPCM:
            raise SoundError(NOT_SADPCM)
        f.seek(offset + x.data_offset)
        data = f.read(x.data_size)
    _say("progress 1 3")
    pcm = sadpcm.decode(data, x.channels)[:, :x.samples]
    _say("progress 2 3")
    _atomic_wav(Path(job["out"]), x.rate, x.channels, np.ascontiguousarray(pcm.T).astype("<i2").tobytes())
    _say("progress 3 3")
    return {"ok": True, "seconds": round(x.samples / x.rate, 3), "channels": x.channels, "rate": x.rate}


def read_wav(path):
    """(float samples (channels, n) in 16-bit units, rate) of a PCM or float WAV."""
    import numpy as np
    info = wav.read_header(path)
    if info.seconds > MAX_SECONDS:
        raise SoundError("That WAV is longer than 15 minutes; use a shorter one.")
    with open(path, "rb") as f:
        f.seek(info.data_offset)
        raw = f.read(info.frames * info.channels * info.bits // 8)
    if info.kind == "float":
        a = np.frombuffer(raw, "<f4" if info.bits == 32 else "<f8").astype(np.float32)
        if not np.isfinite(a).all():
            raise SoundError(BROKEN)
        a *= np.float32(32767.0)
    elif info.bits == 8:
        a = (np.frombuffer(raw, np.uint8).astype(np.float32) - np.float32(128.0)) * np.float32(256.0)
    elif info.bits == 16:
        a = np.frombuffer(raw, "<i2").astype(np.float32)
    elif info.bits == 24:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        del b
        a = np.where(v >= 1 << 23, v - (1 << 24), v).astype(np.float32) / np.float32(256.0)
    else:
        a = np.frombuffer(raw, "<i4").astype(np.float32) / np.float32(65536.0)
    del raw
    return a.reshape(-1, info.channels).T, info.rate


def match_channels(a, channels):
    """`a` (c, n) made `channels` wide: fewer are repeated in turn, more are averaged in turn."""
    import numpy as np
    have = a.shape[0]
    if have == channels:
        return a
    if have < channels:
        return np.stack([a[i % have] for i in range(channels)])
    return np.stack([a[i::channels].mean(0, dtype=np.float32) for i in range(channels)])


def resample(a, rate_in, rate_out):
    """`a` (c, n) at rate_out, through the FFT (no new sound above either rate's limit)."""
    import numpy as np
    if rate_in == rate_out:
        return a
    n = a.shape[1]
    m = max(1, round(n * rate_out / rate_in))
    out = np.empty((a.shape[0], m), np.float32)
    for c in range(a.shape[0]):           # one channel at a time: less memory at once
        spec = np.fft.rfft(a[c])
        keep = min(spec.shape[0], m // 2 + 1)
        full = np.zeros(m // 2 + 1, np.complex128)
        full[:keep] = spec[:keep]
        del spec
        out[c] = np.fft.irfft(full, m) * (m / n)
    return out


def replace_job(job) -> dict:
    import numpy as np
    if __package__:
        from .audio import sadpcm
    else:
        from audio import sadpcm
    original = xvag.read(job["original"], int(job.get("offset") or 0))
    try:
        a, rate = read_wav(job["wav"])
    except wav.WavError as err:
        raise SoundError(str(err)) from None
    _say("progress 1 4")
    notes = []
    if a.shape[0] != original.channels:
        notes.append(f"{a.shape[0]} channel{'s' if a.shape[0] != 1 else ''} made {original.channels}")
    a = match_channels(a, original.channels)
    if rate != original.rate:
        notes.append(f"{rate} Hz made {original.rate} Hz")
    a = resample(a, rate, original.rate)
    _say("progress 2 4")
    pcm = np.clip(np.rint(a), -32768, 32767).astype(np.int16)
    del a
    block = original.block if original.codec == xvag.SADPCM and 0 < original.block <= 64 else 16
    audio = sadpcm.encode(pcm, block, lambda d, t: _say(f"encoding {d} of {t}"))
    _say("progress 3 4")
    out = Path(job["out"])
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.name + ".part")
    part.write_bytes(xvag.build(original, audio, pcm.shape[1], xvag.SADPCM, block))
    os.replace(part, out)
    _say("progress 4 4")
    return {"ok": True, "note": ", ".join(notes), "seconds": round(pcm.shape[1] / original.rate, 3)}


BANK_RATE = 48000           # the rate the game plays a sound bank's PCM sounds at (audio/bnk.py RATE)
BANK_SECONDS = 60           # the longest sound a bank takes (audio/bnk.py MAX_SECONDS)


def bankpcm_job(job) -> dict:
    """The player's WAV as the 16-bit PCM WAV a sound bank takes: 48000 Hz, `channels` channels."""
    import numpy as np
    try:
        info = wav.read_header(job["wav"])
    except wav.WavError as err:
        raise SoundError(str(err)) from None
    if info.seconds > BANK_SECONDS:
        raise SoundError(f"That WAV is longer than {BANK_SECONDS} seconds; a sound in a bank must be shorter.")
    a, rate = read_wav(job["wav"])
    _say("progress 1 3")
    channels = int(job["channels"])
    notes = []
    if a.shape[0] != channels:
        notes.append(f"{a.shape[0]} channel{'s' if a.shape[0] != 1 else ''} made {channels}")
    a = match_channels(a, channels)
    if rate != BANK_RATE:
        notes.append(f"{rate} Hz made {BANK_RATE} Hz")
    a = resample(a, rate, BANK_RATE)
    _say("progress 2 3")
    pcm = np.clip(np.rint(a), -32768, 32767).astype("<i2")
    _atomic_wav(Path(job["out"]), BANK_RATE, channels, np.ascontiguousarray(pcm.T).tobytes())
    _say("progress 3 3")
    return {"ok": True, "note": ", ".join(notes), "seconds": round(pcm.shape[1] / BANK_RATE, 3)}


JOBS = {"wav": decode_job, "replace": replace_job, "bankpcm": bankpcm_job}


def main(argv):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        job = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        run = JOBS[job["job"]]
    except (IndexError, OSError, ValueError, KeyError, TypeError):
        return _answer({"ok": False, "error": "The sound worker was given no job it could read."})
    try:
        import numpy  # noqa: F401
    except ImportError:
        return _answer({"ok": False, "error": f"The Python that handles sounds ({sys.executable}) has no numpy, "
                                              "which it needs."})
    try:
        return _answer(run(job))
    except (SoundError, xvag.XvagError, wav.WavError) as err:
        return _answer({"ok": False, "error": str(err)})
    except OSError as err:
        return _answer({"ok": False, "error": f"A sound file could not be read or written ({err.strerror or err})."})
    except MemoryError:
        return _answer({"ok": False, "error": "There was not enough memory for this sound."})
    except Exception as err:
        return _answer({"ok": False, "error": f"The sound worker stopped on an error ({type(err).__name__}: {err})."})


if __name__ == "__main__":
    sys.exit(main(sys.argv))
