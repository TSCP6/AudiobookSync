"""Remove spoken episode numbers using cached timestamps and local pauses."""

import av
import numpy as np
import re


def after_number(path, data, begin, retry=True):
    tokens = [(w, t, u) for w, t, u in data["tokens"] if begin - 1 < t < begin + 6]
    text = "".join(w for w, t, u in tokens)
    m = re.search(r"[零〇一二三四五六七八九十百千万两0-9]+集", text)
    if not m and retry and begin > 0:
        import speech
        from speech import cpu as session

        with av.open(str(path)) as src:
            track = src.streams.audio[0]
            src.seek(int(max(0, begin - 0.4) / track.time_base), stream=track)
            rs = av.AudioResampler(format="s16", layout="mono", rate=16000)
            buf = []
            for frame in src.decode(audio=0):
                if frame.time < begin:
                    continue
                if not buf:
                    origin = frame.time
                buf.extend(f.to_ndarray().ravel() for f in rs.resample(frame))
                if frame.time >= begin + 8:
                    break
        if not buf:
            return begin
        words = speech.recognize(session(), speech.features(np.concatenate(buf)))
        short = {"tokens": [(w, t + origin, u + origin) for w, t, u in words]}
        return after_number(path, short, begin, False)
    if not m:
        return begin
    ends = [u for w, t, u in tokens for _ in w]
    end = ends[m.end() - 1]
    if not begin < end < begin + 5:
        return begin
    # Word timestamps sometimes fall inside the last syllable. Seek a nearby pause.
    left = max(0, end - 0.25)
    with av.open(str(path)) as src:
        track = src.streams.audio[0]
        src.seek(int(max(0, left - 0.4) / track.time_base), stream=track)
        buf = []
        for frame in src.decode(audio=0):
            if not buf:
                start = frame.time
            buf.append(frame.to_ndarray()[0].astype(float))
            if frame.time > end + 0.85:
                break
        sr = track.rate
    pcm = np.concatenate(buf)
    hop = sr // 100
    levels = np.abs(pcm[: len(pcm) // hop * hop].reshape(-1, hop)).mean(axis=1)
    quiet = np.convolve(levels, np.ones(6) / 6, "valid")
    times = start + (np.arange(len(quiet)) + 3) * hop / sr
    window = (times >= end - 0.045) & (times <= end + 0.58)
    if not window.any():
        return end
    v = quiet[window]
    t = times[window]
    threshold = max(0.0025, np.percentile(levels, 90) * 0.065)
    hits = np.flatnonzero(v < threshold)
    if len(hits):
        return round(float(t[hits[0]]), 3)
    return round(float(t[np.argmin(v * (1 + 4 * abs(t - end - 0.19)))]), 3)
