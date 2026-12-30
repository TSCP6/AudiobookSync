"""Local FunASR BiCIF Paraformer inference, times in seconds of the source track."""

from pathlib import Path
import json, hashlib
import av
import numpy as np
import kaldi_native_fbank as knf
import onnxruntime as ort

BASE = Path(__file__).resolve().parents[1]
MODEL = BASE / ".local" / "model"
HASHES = {
    "am.mvn": "29b3c740a2c0cfc6b308126d31d7f265fa2be74f3bb095cd2f143ea970896ae5",
    "model_quant.onnx": "80fa5c8a87f5ae77ea2dc233ad220b9415343c8681d538e59f019f2acc837694",
    "tokens.json": "2b20c2b12572d682afff84ce1c8d560f67b8b32a4c1f21567411d141ed352127",
}


@__import__("functools").lru_cache(None)
def model(name):
    MODEL.mkdir(parents=True, exist_ok=True)
    path = MODEL / ("ts-" + name)
    if not path.is_file():
        raise ValueError("缺少模型，请运行 install.cmd")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != HASHES[name]:
            raise ValueError(f"模型校验失败，请运行 install.cmd 修复 {path.name}")
    return path


def decode(path):
    resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
    with av.open(path if hasattr(path, "read") else str(path)) as media:
        frames = [
            out.to_ndarray().ravel()
            for f in media.decode(audio=0)
            for out in resampler.resample(f)
        ]
        frames.extend(out.to_ndarray().ravel() for out in resampler.resample(None))
    return np.concatenate(frames)


def features(samples):
    opts = knf.FbankOptions()
    opts.frame_opts.dither = 0
    opts.frame_opts.window_type = "hamming"
    opts.mel_opts.num_bins = 80
    opts.energy_floor = 0
    fb = knf.OnlineFbank(opts)
    fb.accept_waveform(16000, samples.tolist())
    x = np.stack([fb.get_frame(i) for i in range(fb.num_frames_ready)])
    idx = np.arange(0, len(x), 6)[:, None] + np.arange(-3, 4)
    x = x[idx.clip(0, len(x) - 1)].reshape(-1, 560)
    shift, scale = [
        np.array(l.split()[3:-1], dtype=np.float32)
        for l in model("am.mvn").read_text().splitlines()
        if l.startswith("<LearnRateCoef>")
    ]
    return ((x + shift) * scale)[None].astype(np.float32)


from functools import lru_cache


@lru_cache(maxsize=1)
def cpu():
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return ort.InferenceSession(
        str(model("model_quant.onnx")), opts, providers=["CPUExecutionProvider"]
    )


@lru_cache(maxsize=1)
def vocabulary():
    return json.loads(model("tokens.json").read_text(encoding="utf8"))


def recognize(session, x):
    logits, count, alphas, peak = session.run(
        None, {"speech": x, "speech_lengths": np.array([x.shape[1]], np.int32)}
    )
    n = int(count.ravel()[0])
    ids = logits[0, :n].argmax(-1)
    tokens = vocabulary()
    fires = np.flatnonzero(peak.ravel() > 0.9999)
    if len(fires) != n + 1:
        a = alphas.ravel().astype(float).cumsum()
        fires = np.searchsorted(a, np.arange(1, n + 2) * a[-1] / (n + 1))
    times = np.maximum(0, fires - 1.5) * 0.02
    return [
        (tokens[v], round(float(t), 3), round(float(min(u, t + 0.6)), 3))
        for v, t, u in zip(ids, times, times[1:])
        if v not in (0, 2)
    ]
