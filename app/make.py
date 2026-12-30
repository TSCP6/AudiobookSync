"""Local, resumable Chinese narration builder."""

import os, sys, posixpath

os.environ["OPENBLAS_NUM_THREADS"] = "1"
import argparse, csv, gzip, hashlib, json, msvcrt, re, shutil, subprocess, tempfile, threading, zipfile
from datetime import datetime
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import numpy as np
from publication import Publication, verify, require, xml, S
from matching import Book
from engine import Engine
from boundaries import scan
from numbers_audio import after_number
from overlays import chapter, partitions, audio_type

HOME = Path(__file__).resolve().parents[1]
WORK = HOME / ".local" / "projects"
cancelled = threading.Event()


def monitor():
    if os.read(0, 1) == b"x":
        cancelled.set()


def checkpoint():
    if cancelled.is_set():
        print("已停止。已完成的识别记录已保存。")
        raise SystemExit(2)


DEFAULT = HOME / "output"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fingerprint(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def read(p):
    raw = p.read_bytes()
    return json.loads(gzip.decompress(raw) if p.suffix == ".gz" else raw)


def store(p, data):
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    with tempfile.NamedTemporaryFile(
        dir=p.parent, delete=False, suffix=".writing"
    ) as f:
        tmp = Path(f.name)
        f.write(gzip.compress(raw, compresslevel=2) if p.suffix == ".gz" else raw)
    try:
        tmp.replace(p)
    finally:
        tmp.unlink(missing_ok=True)


def numbers(root):
    result = {}
    ignored = []
    require(root.is_dir(), "音频目录不存在")
    for p in sorted(root.rglob("*")):
        if p.suffix.lower() not in (".m4a", ".mp3") or not p.is_file():
            continue
        prefix = re.match(r"^\s*(\d+)(?=\D|$)", p.stem)
        idx = re.search(r"第\s*(\d+)\s*[集回章]", p.stem)
        if not idx and not prefix:
            ignored.append(p)
            continue
        n = int((idx or prefix)[1])
        if idx and prefix and n != int(prefix[1]):
            raise ValueError(f"前缀和集数不一致：{p.name}")
        if n in result:
            raise ValueError(f"重复的第 {n} 集：{result[n].name} 和 {p.name}")
        result[n] = p
    for p in ignored[:5]:
        print("没有集数，已忽略", p.name)
    require(result, "未找到有编号的 M4A 或 MP3")
    return dict(sorted(result.items()))


def options():
    a = argparse.ArgumentParser(description="中文真人听读 EPUB 制作")
    a.add_argument("book", type=Path)
    a.add_argument("audio", type=Path)
    a.add_argument("--out", type=Path, default=DEFAULT)
    a.add_argument("--mode", choices=("auto", "gpu", "cpu"), default="auto")
    a.add_argument("--output-mode", choices=("embedded", "external"), default="embedded",
                   help="embedded 标准内嵌（默认），external 轻量外置")
    a.add_argument("--workers", type=int, choices=range(1, 5), default=3)
    a.add_argument("--start", type=int)
    a.add_argument("--end", type=int)
    a.add_argument("--limit", type=int)
    a.add_argument("--head", type=float, help="跳过开头秒数，默认不剪，提供样本时自动识别")
    a.add_argument("--tail", type=float, help="跳过结尾秒数，默认不剪，提供样本时自动识别")
    a.add_argument("--keep-number", action="store_true")
    a.add_argument("--threshold", type=float, default=0.78)
    a.add_argument("--check", action="store_true")
    a.add_argument("--scan", action="store_true")
    a.add_argument("--desktop", action="store_true", help=argparse.SUPPRESS)
    a.add_argument(
        "--cuts",
        type=Path,
        help="可选 UTF-8 CSV，列为 episode,begin,end，时间为原音频秒数",
    )
    return a


def inspect_book(args):
    paths = numbers(args.audio)
    selected = [
        n
        for n in paths
        if (args.start is None or n >= args.start)
        and (args.end is None or n <= args.end)
    ]
    if args.limit is not None:
        require(args.limit > 0, "处理数量须为正整数")
        selected = selected[: args.limit]
    require(selected, "指定范围没有对应音频")
    for seconds in (args.head, args.tail):
        require(seconds is None or (np.isfinite(seconds) and seconds >= 0), "片头片尾秒数须为非负有限数字")
    require(0.5 <= args.threshold <= 1, "匹配门槛须为 0.5 到 1")
    gaps = [f"{a + 1}～{b - 1}" for a, b in zip(selected, selected[1:]) if b > a + 1]
    if gaps:
        print("以下缺号保留为未配音区段：", ", ".join(gaps[:12]))
    with zipfile.ZipFile(args.book) as z:
        pub = Publication(z)
        print(
            f"《{pub.title}》 EPUB {pub.pkg.get('version')}，{len(pub.entries)} 个正文文件"
        )
    print(
        f"选中 {len(selected)} 集，范围 {selected[0]}～{selected[-1]}，共 {sum(paths[n].stat().st_size for n in selected) / 2**20:.1f} MiB"
    )
    return {n: paths[n] for n in selected}


def custom_cuts(path):
    if not path:
        return {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = csv.DictReader(f)
        require({"episode", "begin", "end"}.issubset(rows.fieldnames or []), "切点 CSV 缺少 episode,begin,end 列")
        cuts = {}
        for i, row in enumerate(rows, 2):
            try:
                n, a, b = int(row["episode"]), float(row["begin"]), float(row["end"])
            except (ValueError,TypeError):
                raise ValueError(f"切点 CSV 第 {i} 行含无效数字") from None
            require(n not in cuts, f"第 {n} 集的切点重复")
            require(0 <= a < b and np.isfinite(b), f"第 {n} 集切点范围无效")
            cuts[n] = (a,b)
        return cuts


def quality(r, threshold):
    if not r["chapters"]:
        return "未定位章节"
    if min(r["rate"], r["audio_rate"]) < threshold:
        return "匹配偏低"
    if r["chapters"] != list(range(r["chapters"][0], r["chapters"][-1] + 1)):
        return "章节不连续"
    if r["first"] - r["begin"] > 45 or r["stop"] - r["last"] > 45:
        return "首尾有长插播或漏读，请设置单集切点"
    return ""


def get_record(n, p, sha, book, runner, project, args, custom, patterns):
    key = fingerprint(
        [
            n,
            sha,
            p.name,
            args.head,
            args.tail,
            args.keep_number,
            custom,
            args.threshold,
            args.template_hash,
            3,
        ]
    )
    aligned = project / (key + ".match.gz")
    if aligned.exists():
        return read(aligned), "复用定位"
    best = None
    last_error = ""
    for step in (24, 10):
        cache = project / f"{sha}-{step}.asr.gz"
        if cache.exists():
            d = read(cache)
        else:
            d = runner.process(n, p, step)
            require(digest(p) == sha, f"处理时音频已变化：{p.name}")
            store(cache, d)
        d.update(filename=p.name, episode=n, sha256=sha)
        dur = d["duration"]
        start, stop = 0, dur
        if custom is not None:
            start, stop = custom
        else:
            if patterns and (args.head is None or args.tail is None):
                import av

                with av.open(str(p)) as stream:
                    rate = stream.streams.audio[0].codec_context.sample_rate
                if rate == 44100 and dur >= 45:
                    found = scan({n: p}, patterns)[str(n)]
                    start = found["begin"]
                    stop = min(dur, found["stop"])
            if args.head is not None:
                start = args.head
            if args.tail is not None:
                stop = dur - args.tail
        require(0 <= start < stop <= dur, "手工设置的切点超出音频时长")
        book.cuts[str(n)] = dict(
            begin=start,
            stop=stop,
            kind="auto" if stop < dur else "none",
            filename=p.name,
            duration=dur,
        )
        try:
            r = book.locate(d)
        except (ValueError, IndexError) as exc:
            last_error = str(exc)
            continue
        if custom is None and not args.keep_number:
            r["begin"] = after_number(p, d, start)
        require(r["begin"] < stop, "去报数时间异常")
        if best is None or min(r["rate"], r["audio_rate"]) > min(
            best["rate"], best["audio_rate"]
        ):
            best = r
        if not quality(r, args.threshold):
            store(aligned, r)
            return r, "短窗口重试" if step == 10 else "通过"
    if best:
        return best, quality(best, args.threshold)
    raise ValueError(last_error or "未匹配到正文")


def checker():
    java = shutil.which("java")
    require(java, "缺少 Java，请安装 JDK 17 或关闭 EPUBCheck")
    from importlib.util import find_spec
    spec = find_spec("epubcheck")
    require(spec, "请运行 install.cmd 安装 EPUBCheck 组件")
    jar = Path(spec.origin).parent / "epubcheck.jar"
    require(jar.is_file(), "找不到 EPUBCheck，请重新运行 install.cmd")
    return java, jar


def run_check(path, report):
    java, jar = checker()
    with report.open("wb") as log:
        ret = subprocess.run(
            [java, "-Xmx3g", "-jar", str(jar), str(path)],
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    print(report.read_text(encoding="utf8", errors="replace")[-400:])
    require(ret.returncode == 0, "EPUBCheck 未通过，报告位于 " + str(report))


def main(args):
    if args.desktop:
        threading.Thread(target=monitor, daemon=True).start()
    for attr in ("book", "audio", "out"):
        setattr(args, attr, getattr(args, attr).resolve())
    external = args.output_mode == "external"
    require(not (external and args.check), "外置扩展使用内置校验，请去掉 --check")
    paths = inspect_book(args)
    if args.scan:
        return
    if args.check:
        checker()
    from speech import model, HASHES
    for name in HASHES:
        model(name)
    args.out.mkdir(parents=True, exist_ok=True)
    project = WORK / fingerprint([digest(args.book), str(args.audio).casefold()])[:24]
    project.mkdir(exist_ok=True, parents=True)
    custom = custom_cuts(args.cuts)
    print("项目记录", project)
    with (project / "run.lock").open("a+b") as lock, zipfile.ZipFile(args.book) as src:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise RuntimeError("这本书已在处理中")
        pub = Publication(src)
        require(
            not any(e.get("media-overlay") for e in pub.items.values()),
            "请使用没有内嵌配音的原始电子书",
        )
        print("正在建立全书读音索引…")
        book = Book(pub)
        runner = Engine(args.mode)
        template = HOME / ".local" / "intro.npz"
        patterns = None
        if template.is_file():
            with np.load(template,allow_pickle=False) as f:
                patterns = [f[k] for k in ("head","foot","alternate")]
            args.template_hash = digest(template)
        else:
            args.template_hash = None
        state = project / ("last-external.json" if external else "last.json")
        previous = read(state) if state.exists() else {}
        results = {}
        errors = {}
        notes = {}
        hashes = {}

        def one(n):
            if cancelled.is_set():
                return None
            p = paths[n]
            sha = digest(p)
            hashes[n] = sha
            return get_record(
                n, p, sha, book, runner, project, args, custom.get(n), patterns
            )

        with ThreadPoolExecutor(args.workers) as pool:
            jobs = {pool.submit(one, n): n for n in paths}
            for i, job in enumerate(as_completed(jobs), 1):
                checkpoint()
                n = jobs[job]
                try:
                    r, note = job.result()
                    results[n] = r
                    notes[n] = note
                    reason = quality(r, args.threshold)
                    if reason:
                        errors[n] = reason
                    print(
                        f"[{i}/{len(paths)}] 第{n}集 {note}  原文 {r['rate']:.1%}  录音 {r['audio_rate']:.1%}  "
                        + " / ".join(book.chapters[k]["title"] for k in r["chapters"])
                    )
                except Exception as e:
                    errors[n] = str(e)
                    print(f"[{i}/{len(paths)}] 第{n}集失败 {e}")
        gaps = {}
        for n in sorted(results):
            if n - 1 not in results or n - 1 in errors or n in errors:
                continue
            gap = results[n]["start"] - results[n - 1]["end"]
            gaps[n] = gap
            if not -30 <= gap <= 180:
                errors[n] = "与上一集不连续，请检查音频顺序或切点"
        report = project / "report.csv"
        with report.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(
                [
                    "集数",
                    "音频",
                    "状态",
                    "章节",
                    "原文匹配",
                    "录音匹配",
                    "播放起点秒",
                    "播放终点秒",
                    "和前集间隔字数",
                ]
            )
            for n, p in paths.items():
                r = results.get(n, {})
                w.writerow(
                    [
                        n,
                        p.name,
                        errors.get(n, notes.get(n, "")),
                        " / ".join(
                            book.chapters[k]["title"] for k in r.get("chapters", [])
                        ),
                        *[
                            r.get(k, "")
                            for k in ["rate", "audio_rate", "begin", "stop"]
                        ],
                        gaps.get(n, ""),
                    ]
                )
        print("报告", report)
        if errors:
            n = min(errors)
            raise ValueError(
                f"有 {len(errors)} 集待复查，首个为第 {n} 集：{errors[n]}。未生成新书，已保存进度。"
            )
        records = dict(sorted(results.items()))
        groups = partitions(book, records)
        label = f"{pub.title}（真人同步·{min(paths)}–{max(paths)} 集）"
        links = bounds = None
        if external:
            label += "·外置"
            links, bounds = {}, {}
            for n, p in paths.items():
                key = f"OEBPS/abs-v1/{p.stat().st_size}-{hashes[n]}{p.suffix.lower()}"
                require(key not in bounds, f"第{n}集与其他集音频重复")
                links[n] = posixpath.relpath(key, pub.folder or ".")
                bounds[key] = (p.name, round(records[n]["begin"] * 1000),
                               round(records[n]["stop"] * 1000))
        filename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", label)[:110]
        prev = Path(previous.get("file", ""))
        reuse = (
            prev.is_file()
            and prev.stat().st_size == previous.get("size")
            and prev.stat().st_mtime_ns == previous.get("mtime")
        )
        signatures = {
            str(k): fingerprint(
                [
                    [
                        p["ep"],
                        p["part"],
                        p["begin"],
                        p["stop"],
                        [hashes[p["ep"]], paths[p["ep"]].name] if external else hashes[p["ep"]],
                        p["pairs"],
                    ]
                    for p in parts
                ]
            )
            for k, parts in groups.items()
        }
        if (
            reuse
            and signatures == previous.get("signatures")
            and args.out == prev.parent
        ):
            if args.check:
                run_check(prev, project / "EPUBCheck.log")
            print("内容无变化，沿用成品", prev)
            return
        require(
            shutil.disk_usage(args.out).free
            > args.book.stat().st_size
            + (0 if external else sum(p.stat().st_size for p in paths.values()) * 2)
            + 100000000,
            "磁盘空间不足" if external else "磁盘空间不足，需预留约两份音频的空间",
        )
        dest = args.out / (filename + ".epub")
        if dest.exists():
            dest = args.out / (
                filename + datetime.now().strftime("-%Y%m%d-%H%M%S-%f.epub")
            )
        pub.prepare(label)
        if external:
            index = "META-INF/audiobooksync.json"
            require(index not in pub.names, "原书已有外置索引")
            pub.changed[index] = json.dumps(
                {k.removeprefix("OEBPS/"): v[0] for k,v in bounds.items()},
                ensure_ascii=False,
            ).encode()
        import contextlib

        with (
            tempfile.TemporaryDirectory(dir=args.out, prefix="abs-") as td,
            zipfile.ZipFile(prev) if reuse else contextlib.nullcontext() as old,
        ):
            folder = Path(td)
            assets = []
            total = 0
            reused = 0
            for i, (k, parts) in enumerate(sorted(groups.items()), 1):
                checkpoint()
                ch = book.chapters[k]
                mid = f"abs-mo{k}"
                if old and signatures[str(k)] == previous["signatures"].get(str(k)):
                    doc = old.read(ch["path"])
                    smil = old.read(pub.path(mid + ".smil"))
                    audio = []
                    ms = previous["durations"][str(k)]
                    for file in (() if external else dict.fromkeys(
                        e.get("src") for e in xml(smil).iter(S + "audio")
                    )):
                        require(
                            re.fullmatch(r"abs-rec-\d+-\d+\.(?:mp3|m4a)", file),
                            "上一版资源路径异常",
                        )
                        audio.append((Path(file).stem, file))
                        with (
                            old.open(pub.path(file)) as inp,
                            (folder / file).open("xb") as out,
                        ):
                            shutil.copyfileobj(inp, out, 1024 * 1024)
                    reused += 1
                else:
                    doc, smil, audio, ms, _ = chapter(ch, parts, pub, paths, folder, links)
                require(ms > 0 and (external or audio), "无有效播放片段")
                pub.items[ch["id"]].set("media-overlay", mid)
                pub.changed[ch["path"]] = doc
                pub.changed[pub.path(mid + ".smil")] = smil
                pub.add(mid, mid + ".smil", "application/smil+xml")
                for ident, name in audio:
                    pub.add(ident, name, audio_type(name))
                    assets.append(folder / name)
                pub.duration(ms, mid)
                total += ms
                previous.setdefault("durations", {})[str(k)] = ms
                if i % 20 == 0 or i == len(groups):
                    print(f"合并章节 {i}/{len(groups)}，沿用 {reused} 章")
            pub.duration(total)
            temp = folder / "result.epub"
            print("正在写入电子书…")
            pub.write(temp, assets)
            checkpoint()
            verify(pub, temp, bounds)
            checkpoint()
            if args.check:
                run_check(temp, project / "EPUBCheck.log")
            checkpoint()
            require(not dest.exists(), "目标已存在，请重新选择输出位置")
            temp.rename(dest)
        store(
            state,
            dict(
                file=str(dest),
                size=dest.stat().st_size,
                mtime=dest.stat().st_mtime_ns,
                signatures=signatures,
                durations=previous["durations"],
            ),
        )
        print("成品", dest)


if __name__ == "__main__":
    try:
        main(options().parse_args())
    except Exception as e:
        print("处理停止：", e)
        import traceback

        traceback.print_exc()
        sys.exit(1)
