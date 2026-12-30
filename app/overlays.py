from publication import X, EP, S, E, clock, dump, Publication
from pathlib import Path
from collections import defaultdict
import av, io


def trim(path, begin, end):
    # Copy compressed packets, retaining the original sampling rate and channels.
    mp3 = Path(path).suffix.lower() == ".mp3"
    buf = io.BytesIO()
    offset = None
    with (
        av.open(str(path)) as src,
        av.open(buf, mode="w", format="mp3" if mp3 else "mp4") as dest,
    ):
        track = src.streams.audio[0]
        if track.codec_context.name not in (("mp3", "mp3float") if mp3 else ("aac",)):
            raise ValueError(f"扩展名和音频编码不匹配：{path}")
        out = dest.add_stream_from_template(track)
        for packet in src.demux(track):
            if packet.pts is None or float(packet.pts * packet.time_base) < begin:
                continue
            if float(packet.pts * packet.time_base) >= end:
                break
            if offset is None:
                offset = packet.pts
            packet.pts -= offset
            packet.dts -= offset
            packet.stream = out
            dest.mux(packet)
        if offset is None:
            raise ValueError(f"裁剪范围内没有音频：{begin}～{end}")
        origin = float(offset * track.time_base)
    with av.open(io.BytesIO(buf.getvalue())) as test:
        length = test.duration // 1000
        next(test.decode(audio=0))
    return buf.getvalue(), origin, length


def partitions(book, eps):
    """An episode may contain the end of one chapter and the beginning of another."""
    chunks = defaultdict(list)
    for n, r in eps.items():
        if not r["chapters"]:
            raise ValueError(f"第{n}集无有效章节")
        curr = r["begin"]
        groups = [
            (k, [(i, t, u) for i, t, u in r["pairs"] if book.chapter(i) == k])
            for k in r["chapters"]
        ]
        for ix, (k, ps) in enumerate(groups):
            end = r["stop"]
            if ix + 1 < len(groups):
                i, t, u = groups[ix + 1][1][0]
                gap = i - book.chapters[groups[ix + 1][0]]["start"]
                end = max(
                    ps[-1][1] + 0.03, t - min(0.22 * gap + 0.04, max(0, t - ps[-1][2]))
                )
            if end <= curr:
                raise ValueError(f"Bad chapter boundary {n}")
            chunks[k].append(dict(ep=n, part=ix, begin=curr, stop=end, pairs=ps))
            curr = end
    return chunks


def spans(ch, parts):
    anchors = {}
    # In overlaps, favor the earlier take. Never assign the same words twice.
    floor = ch["start"]
    for part in parts:
        part["pairs"] = [(i, t, u) for i, t, u in part["pairs"] if i >= floor]
        if not part["pairs"]:
            raise ValueError(f"duplicate take {part['ep']}")
        for i, t, u in part["pairs"]:
            anchors[i] = (part["ep"], t, u)
        floor = part["pairs"][-1][0] + 1
    joins = [p["pairs"][0][0] for p in parts[1:]]
    lines = []
    for line in ch["lines"]:
        internal = [ix for ix in joins if line["start"] < ix < line["end"]]
        if internal and not line["whole"]:
            coords = [j for j, c in enumerate(line["text"]) if c.isalnum()]
            offset = 0
            for ix in internal:
                cut = coords[ix - line["start"]]
                while cut > offset and line["text"][cut - 1] in "“‘「『":
                    cut -= 1
                if cut > offset:
                    lines.append(dict(line, end=ix, text=line["text"][offset:cut]))
                offset = cut
            lines.append(dict(line, start=internal[-1], text=line["text"][offset:]))
        else:
            lines.append(dict(line))
    rows = []
    for l in lines:
        hits = [i for i in range(l["start"], l["end"]) if i in anchors]
        l["hits"] = len(hits)
        l["length"] = l["end"] - l["start"]
        if (
            hits
            and (len(hits) >= 2 or l["length"] <= 3)
            and len(hits) >= l["length"] * 0.18
        ):
            ep, t, u = anchors[hits[0]]
            l["ep"] = ep
            l["at"] = round(t - min(0.65, 0.17 * (hits[0] - l["start"])), 3)
        # Merge short dialogue labels with an adjacent utterance in that paragraph.
        if rows and rows[-1]["p"] == l["p"] and not ("ep" in rows[-1] and "ep" in l):
            prev = rows.pop()
            l = dict(
                prev if "ep" in prev else l,
                start=prev["start"],
                end=l["end"],
                text=prev["text"] + l["text"],
                hits=prev["hits"] + l["hits"],
                length=prev["length"] + l["length"],
            )
        rows.append(l)
    return rows


def audio_type(filename):
    return {".mp3": "audio/mpeg", ".m4a": "audio/mp4"}[Path(filename).suffix.lower()]


def chapter(ch, parts, publication, paths, folder, external=None):
    doc = publication.document(ch)
    old = "".join(doc.itertext())
    paras = Publication.paragraphs(doc)
    rows = spans(ch, parts)
    for p in paras:
        if not len(p):
            p.text = None
    for j, line in enumerate(rows, 1):
        p = paras[line["p"]]
        node = p if line["whole"] else E.SubElement(p, X + "span")
        if not line["whole"]:
            node.text = line["text"]
        ident = node.get("id") or f"abs-sync{ch['order']}-{j}"
        node.set("id", ident)
        line["id"] = ident
    if "".join(doc.itertext()) != old:
        raise ValueError("Text changed")
    smil = E.Element(S + "smil", version="3.0", nsmap={None: S[1:-1], "epub": EP})
    seq = E.SubElement(
        E.SubElement(smil, S + "body"), S + "seq", {"{" + EP + "}textref": ch["href"]}
    )
    dur = 0
    assets = []
    for ix, part in enumerate(parts):
        ep = part["ep"]
        name = f"abs-rec-{ep:04}-{part['part'] + 1}"
        filename = name + paths[ep].suffix.lower()
        audio_path = folder / filename
        selected = [l for l in rows if l.get("ep") == ep]
        if not selected:
            raise ValueError(f"no anchors {ep}")
        mp3 = filename.endswith(".mp3")
        if external is not None:
            # Original decoder timeline. No remux, codec pre-roll or PTS reset.
            filename = external[ep]
            origin = 0
            skip = round(part["begin"] * 1000)
            length = round(part["stop"] * 1000)
        else:
            # Include MP3 decoder pre-roll for the bit reservoir. SMIL skips it.
            begin = max(0, part["begin"] - 0.16) if mp3 else part["begin"]
            audio, origin, length = trim(paths[ep], begin, part["stop"])
            skip = max(0, round((part["begin"] - origin) * 1000)) if mp3 else 0
            audio_path.write_bytes(audio)
            assets.append((name, filename))
        dur += length - skip
        if (
            ix == 0
            and part["part"] == 0
            and selected[0]["at"] - (part["begin"] if external else origin) > 0.65
            and part["pairs"][0][0] - ch["start"] < 15
            and len(doc.find(X + "body"))
            and doc.find(X + "body")[0].tag == X + "h2"
        ):
            # Match episode announcement to the existing heading only at chapter start.
            h = doc.find(X + "body")[0]
            ident = h.get("id") or f"abs-sync{ch['order']}-title"
            h.set("id", ident)
            heading = dict(id=ident, text="".join(h.itertext()), p=-1, ep=ep, at=origin)
            selected.insert(0, heading)
            rows.insert(0, heading)
        # Mid-chapter announcements play at the beginning of the next text span.
        starts = [skip]
        for j, l in enumerate(selected[1:], 1):
            t = round((l["at"] - origin) * 1000)
            starts.append(
                min(max(starts[-1] + 35, t), length - 35 * (len(selected) - j))
            )
        for l, a, b in zip(selected, starts, starts[1:] + [length]):
            if not 0 <= a < b <= length:
                raise ValueError(f"Bad time {ep}")
            l.update(
                file=filename,
                begin_ms=a,
                end_ms=b,
                source_start=round(origin + a / 1000, 3),
                source_end=round(origin + b / 1000, 3),
            )
            par = E.SubElement(seq, S + "par", id="par-" + l["id"])
            E.SubElement(par, S + "text", src=ch["href"] + "#" + l["id"])
            E.SubElement(
                par, S + "audio", src=filename, clipBegin=clock(a), clipEnd=clock(b)
            )
    return dump(doc), dump(smil), assets, dur, rows
