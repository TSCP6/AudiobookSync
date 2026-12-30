"""Download verified ASR files, then optionally split the ONNX graph locally."""
import hashlib
from pathlib import Path
import shutil
import sys
from urllib.request import urlopen
from speech import MODEL, HASHES, cpu

BASE = "https://www.modelscope.cn/models/iic/speech_paraformer-large-vad-punc_asr_nat-zh-cn-16k-common-vocab8404-onnx/resolve/master/"


def valid(path, expected):
    if not path.is_file():
        return False
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == expected


def download():
    MODEL.mkdir(parents=True, exist_ok=True)
    for name, expected in HASHES.items():
        dest = MODEL / ("ts-" + name)
        if valid(dest, expected):
            continue
        print("下载并校验", name, flush=True)
        temp = dest.with_suffix(".part")
        try:
            with urlopen(BASE + name, timeout=90) as source, temp.open("wb") as out:
                shutil.copyfileobj(source, out, 1024 * 1024)
            if not valid(temp, expected):
                raise ValueError(f"{name} 哈希不符，未安装。请检查网络和上游模型版本。")
            temp.replace(dest)
        finally:
            temp.unlink(missing_ok=True)


def split():
    import onnx
    from onnx import TensorProto as T, helper
    graph = onnx.load(MODEL / "ts-model_quant.onnx")
    y = "/encoder/after_norm/Add_1_output_0"
    alpha = "/predictor/Add_output_0"
    frames = "frame_fires.3"
    for name, shape in [(y,[1,None,512]),(alpha,[1,None]),(frames,[1,None,512])]:
        graph.graph.value_info.append(helper.make_tensor_value_info(name,T.FLOAT,shape))
    inputs = ["speech","speech_lengths"]
    for file, start, end in [
        ("front",inputs,[y,alpha,"token_num","us_alphas"]),
        ("back",inputs+[y,frames],["logits"])
    ]:
        part = onnx.utils.Extractor(graph).extract_model(start,end)
        onnx.checker.check_model(part)
        target = MODEL / (file + ".onnx")
        tmp = target.with_suffix(".tmp")
        onnx.save(part,tmp)
        tmp.replace(target)


if __name__ == "__main__":
    download()
    cpu()
    if sys.argv[1] == "gpu":
        split()
        from engine import cuda
        try:
            cuda()
        except Exception as error:
            print("GPU 初始化异常，自动模式将使用 CPU。", error)
