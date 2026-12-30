import os, sys, threading
from pathlib import Path
import numpy as np, speech

here = speech.MODEL
import onnxruntime as ort


def cuda():
    if not (here / "front.onnx").is_file() or "CUDAExecutionProvider" not in ort.get_available_providers():
        raise RuntimeError("未安装 GPU 组件，请运行 install.cmd 选择 NVIDIA")
    os.environ["PATH"] = (
        os.pathsep.join(
            str(p)
            for p in (Path(sys.prefix) / "Lib/site-packages/nvidia").glob("*/bin")
        )
        + os.pathsep
        + os.environ["PATH"]
    )
    ort.preload_dlls(directory="")
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    opts.log_severity_level = 4
    s = ort.InferenceSession(
        str(here / "front.onnx"),
        opts,
        providers=[
            (
                "CUDAExecutionProvider",
                {
                    "cudnn_conv_algo_search": "HEURISTIC",
                    "arena_extend_strategy": "kSameAsRequested",
                },
            ),
            "CPUExecutionProvider",
        ],
    )
    if s.get_providers()[0] != "CUDAExecutionProvider":
        raise RuntimeError("CUDA 初始化失败，请检查显卡驱动")
    s.disable_fallback()
    dec = ort.InferenceSession(
        str(here / "back.onnx"), opts, providers=["CPUExecutionProvider"]
    )

    class Split:
        def run(self, _, feed):
            y, alpha, count, us = s.run(None, feed)
            n = int(count[0])
            if not n:
                return np.zeros((1, 0, 1)), count, us, np.zeros_like(us)
            # Integrate the overlap of each frame with the unit intervals for output tokens.
            ends = alpha[0].cumsum(dtype=np.float64)[: y.shape[1]]
            starts = np.r_[0, ends[:-1]]
            ids = np.arange(n)[:, None]
            weights = np.maximum(0, np.minimum(ends, ids + 1) - np.maximum(starts, ids))
            frames = (weights.astype("float32") @ y[0])[None]
            logits = dec.run(
                None,
                dict(
                    feed,
                    **{
                        "/encoder/after_norm/Add_1_output_0": y,
                        "frame_fires.3": frames,
                    },
                ),
            )[0]
            return logits, count, us, np.zeros_like(us)

        def get_providers(self):
            return s.get_providers()

    return Split()


def trans(s, p, step=24):
    x = speech.decode(p)
    dur = len(x) / 16000
    rows = []

    def window(start, stop):
        off = max(0, start - 3)
        a = speech.recognize(s, speech.features(x[off * 16000 : (stop + 3) * 16000]))
        rows.extend(
            [w, round(l + off, 3), round(r + off, 3)]
            for w, l, r in a
            if start <= off + (l + r) / 2 < stop
        )

    for start in range(0, int(np.ceil(dur)), step):
        try:
            window(start, start + step)
        except Exception as exc:
            if step <= 10 or "broadcast" not in str(exc).lower():
                raise
            print(f"{p.name} 的第 {start} 秒附近解码异常，仅将这段拆短重试")
            for j in range(start, min(start + step, int(np.ceil(dur))), 10):
                window(j, min(j + 10, start + step))
    return dict(tokens=rows, duration=dur, filename=p.name, device=s.get_providers()[0])


class Engine:
    def __init__(self, mode):
        self.mode = mode
        self.session = None
        self.lock = threading.Lock()

    def process(self, n, p, step):
        with self.lock:
            if self.session is None:
                if self.mode != "cpu":
                    try:
                        self.session = cuda()
                        print("CUDA 已启用，使用 GPU 编码与 CPU 解码")
                    except Exception as exc:
                        if self.mode == "gpu":
                            raise
                        print("CUDA 不可用，切换 CPU", exc)
                if self.session is None:
                    self.session = speech.cpu()
            session = self.session
        try:
            return trans(session, p, step)
        except Exception as exc:
            if (
                self.mode != "auto"
                or session.get_providers()[0] == "CPUExecutionProvider"
            ):
                raise
            print(f"第{n}集 GPU 解码异常，单独使用 CPU 重试", str(exc)[:90])
            return trans(speech.cpu(), p, 10)
