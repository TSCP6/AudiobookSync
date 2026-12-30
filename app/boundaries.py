import av, numpy as np


def envelopes(path):
    def extract(src, offset):
        src.seek(int(offset * 1e6))
        groups = []
        for f in src.decode(audio=0):
            if f.time is None:
                continue
            if f.time > offset + 33:
                break
            if not groups:
                t0 = f.time
            groups.append(f.to_ndarray()[0])
        pcm = np.concatenate(groups)
        # 5ms steps. Sampling rate 44100 Hz. A single channel suffices.
        vals = np.abs(pcm[::2].astype("float64"))
        ix = (np.arange(0, len(vals) - 111, 110.25)).astype(int)
        sums = np.r_[0.0, vals.cumsum()]
        return t0, np.log1p((sums[ix + 110] - sums[ix]) * 100)

    with av.open(str(path)) as s:
        duration = s.duration / 1e6
        return duration, extract(s, 0), extract(s, max(0, duration - 32))


def find(pattern, stream):
    offset, b = stream
    a = pattern - pattern.mean()
    n = len(a)

    def sums(x):
        c = np.r_[0.0, x.cumsum()]
        return c[n:] - c[:-n]

    corr = np.correlate(b, a, mode="valid") / np.sqrt(
        np.maximum(1e-9, (a * a).sum() * (sums(b * b) - sums(b) ** 2 / n))
    )
    k = int(corr.argmax())
    return round(offset + k / 200, 4), round(float(corr[k]), 3)


def scan(files, patterns):
    head, foot, alternate = patterns
    bounds = {}
    for n, path in files.items():
        duration, a, b = envelopes(path)
        ha, hs = find(head, a)
        fa, fs = find(foot, b)
        alt, score = find(alternate, b)
        # Retain episode number after the shared promo, leave a short tail after narration.
        start = round(ha + 15.85, 3) if hs >= 0.67 else 0
        end = round(fa - 1.55, 3) if fs >= 0.67 else duration
        kind = "standard" if fs >= 0.67 else "none"
        if kind == "none" and score >= 0.67:
            end = round(alt - 1.15, 3)
            kind = "short"
        bounds[str(n)] = dict(
            duration=duration,
            begin=start,
            stop=end,
            head=hs,
            foot=fs,
            tail=round(duration - end, 3),
            short=score,
            kind=kind,
            filename=path.name,
        )
    return bounds
