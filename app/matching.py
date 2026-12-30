import re


def key(text):
    return [c for c in text.lower() if c.isalnum()]


def split(text):
    parts = re.findall(r".+?(?:[。！？；]+[”’」』]*|$)", text, re.S)
    result = []
    for part in parts:
        while len(part) > 40:
            candidates = [
                m.end() for m in re.finditer("[，：、]", part[:36]) if m.end() >= 10
            ]
            if not candidates:
                break
            pos = min(candidates, key=lambda x: abs(x - 24))
            result.append(part[:pos])
            part = part[pos:]
        if part:
            result.append(part)
    if "".join(result) != text:
        raise ValueError("Text segmentation changed content")
    return result


import bisect, functools, collections
from rapidfuzz.distance import Levenshtein
from rapidfuzz.fuzz import partial_ratio_alignment
from pypinyin import lazy_pinyin


@functools.lru_cache(None)
def sound(c):
    return lazy_pinyin(c)[0]


class Book:
    def __init__(self, publication):
        self.first = 1
        self.chapters = {}
        self.cuts = {}
        self.boundaries = []
        self.chars = []
        for entry in publication.entries:
            doc = publication.document(entry)
            lines = []
            start = len(self.chars)
            for pi, para in enumerate(publication.paragraphs(doc)):
                text = "".join(para.itertext())
                for piece in split(text) if not len(para) else [text]:
                    i = len(self.chars)
                    self.chars.extend(key(piece))
                    lines.append(
                        dict(
                            p=pi,
                            start=i,
                            end=len(self.chars),
                            text=piece,
                            whole=bool(len(para)),
                        )
                    )
            if len(self.chars) == start:
                continue
            k = len(self.chapters) + 1
            self.boundaries.append(start)
            self.chapters[k] = dict(
                entry, order=k, start=start, end=len(self.chars), lines=lines
            )
        if not self.chapters:
            raise ValueError("没有找到可匹配的中文段落")
        self.syl = [sound(c) for c in self.chars]
        self.index = {}
        for i in range(0, len(self.syl) - 7, 2):
            k = tuple(self.syl[i : i + 8])
            self.index[k] = i if k not in self.index else -1

    def chapter(self, i):
        return bisect.bisect_right(self.boundaries, i) + self.first - 1

    def locate(self, d):
        duration = d["duration"]
        cut = self.cuts[str(d["episode"])]
        if abs(cut["duration"] - duration) > 0.5 or cut["filename"] != d["filename"]:
            raise ValueError("source changed since trim scan")
        begin, end = cut["begin"], cut["stop"]
        has_tail, has_intro = cut["kind"] != "none", begin > 0
        heard = [
            (c, t, u)
            for w, t, u in d["tokens"]
            if begin <= t < end and "<" not in w
            for c in key(w)
        ]
        title = re.split(
            r"（|\(|-有任何", re.split(r"第\s*\d+\s*[集章回]", d["filename"])[-1]
        )[0].strip(" -")
        syll = [sound(c) for c in key(title)]
        # Keep the announcement in the recording but exclude it from body matching.
        for j, (c, t, u) in enumerate(heard[:10]):
            if t > begin + 5:
                break
            if c == "集" and syll and heard[j + 1 :]:
                heard = heard[j + 1 :]
                possible = [sound(c) for c, t, u in heard[: len(syll) + 4]]
                scores = [
                    (Levenshtein.normalized_similarity(syll, possible[:k]), -k)
                    for k in range(1, len(possible) + 1)
                ]
                best, minus = max(scores)
                if best >= 0.65:
                    heard = heard[-minus:]
                break
        hs = [sound(w) for w, t, u in heard]
        anchors = []
        for j in range(len(hs) - 7):
            i = self.index.get(tuple(hs[j : j + 8]), -1)
            if i >= 0:
                anchors.append((i, j))
        if len(anchors) < 6:
            raise ValueError(f"第{d['episode']}集缺少文字匹配")
        offsets = sorted(i - j for i, j in anchors)
        center = offsets[len(offsets) // 2]
        anchors = [(i, j) for i, j in anchors if abs(i - j - center) < 450]
        if not anchors:
            raise ValueError("未找到一致的正文位置")
        i0, j0 = anchors[0]
        i1, j1 = anchors[-1]
        # Independently snap the two ends, then calculate a monotonic edit path.
        left = max(0, i0 - j0 - 130)
        right = min(len(self.syl), i1 + len(hs) - j1 + 130)
        if right - left > len(hs) + 1300 or i1 <= i0:
            raise ValueError("inconsistent anchors")
        edge = partial_ratio_alignment(hs[:95], self.syl[left : left + 350])
        a = left + edge.dest_start
        edge = partial_ratio_alignment(
            hs[-95:], self.syl[max(left, right - 350) : right]
        )
        b = max(left, right - 350) + edge.dest_end
        if a > i0:
            a = i0
        if b < i1 + 8:
            b = i1 + 8
        hits = []
        for op, i, j, x, y in Levenshtein.opcodes(self.syl[a:b], hs):
            if op == "equal":
                hits.extend((a + k, x + k - i) for k in range(i, j))
        good = [
            k
            for k in range(len(hits) - 6)
            if max(hits[k + 6][q] - hits[k][q] for q in (0, 1)) <= 10
        ]
        if not good:
            raise ValueError("连续匹配片段不足")
        hits = hits[good[0] : good[-1] + 7]
        a = hits[0][0]
        b = hits[-1][0] + 1
        pairs = [(i, heard[j][1], heard[j][2]) for i, j in hits]
        counts = collections.Counter(self.chapter(i) for i, j in hits)
        chapters = sorted(k for k, v in counts.items() if v >= 10)
        literal = sum(self.chars[i] == heard[j][0] for i, j in hits)
        return dict(
            ep=d["episode"],
            name=d["filename"],
            duration=duration,
            sha256=d["sha256"],
            start=a,
            end=b,
            hits=len(hits),
            literal=literal,
            spoken=len(heard),
            first=pairs[0][1],
            last=pairs[-1][2],
            rate=round(len(hits) / (b - a), 4),
            audio_rate=round(len(hits) / len(heard), 4),
            intro=has_intro,
            outro=has_tail,
            begin=begin,
            stop=round(end, 3),
            chapters=chapters,
            pairs=pairs,
        )
