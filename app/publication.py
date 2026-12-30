"""EPUB 2/3 input, portable internal links, EPUB 3 output and integrity checks."""

import zipfile, re, posixpath, uuid
from datetime import datetime, timezone
from urllib.parse import unquote, quote, urlsplit
from lxml import etree as E

O = "{http://www.idpf.org/2007/opf}"
X = "{http://www.w3.org/1999/xhtml}"
DC = "{http://purl.org/dc/elements/1.1/}"
EP = "http://www.idpf.org/2007/ops"
S = "{http://www.w3.org/ns/SMIL}"


def xml(b):
    return E.fromstring(b, E.XMLParser(resolve_entities=False, no_network=True))


def dump(x):
    return E.tostring(x, encoding="utf-8", xml_declaration=True)


def clock(ms):
    return (
        f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02}.{ms % 1000:03}"
    )


def millis(t):
    h, m, s = t.split(":")
    return (int(h) * 3600 + int(m) * 60) * 1000 + round(float(s) * 1000)


def resolve(base, href):
    u = urlsplit(href)
    if u.scheme or u.netloc:
        raise ValueError("不支持外置章节 " + href)
    if not u.path:
        return base
    name = posixpath.normpath(posixpath.join(posixpath.dirname(base), unquote(u.path)))
    if name.startswith(("../", "/")) or "\\" in name:
        raise ValueError("非法书内路径 " + name)
    return name


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


class Publication:
    def __init__(self, z):
        self.z = z
        self.names = set(z.namelist())
        require(len(self.names) == len(z.namelist()), "EPUB 存在重复文件")
        self.opf = (
            xml(z.read("META-INF/container.xml"))
            .find(".//{*}rootfile")
            .get("full-path")
        )
        self.folder = posixpath.dirname(self.opf)
        self.pkg = xml(z.read(self.opf))
        self.meta = self.pkg.find(O + "metadata")
        self.man = self.pkg.find(O + "manifest")
        self.title = self.meta.findtext(DC + "title") or "新书"
        self.old = self.pkg.get("version", "").startswith("2")
        self.ncx = None
        self.navigation = None
        self.items = {e.get("id"): e for e in self.man if e.tag == O + "item"}
        for e in self.items.values():
            if "nav" in e.get("properties", "").split():
                self.navigation = resolve(self.opf, e.get("href"))
            if e.get("media-type") == "application/x-dtbncx+xml":
                self.ncx = resolve(self.opf, e.get("href"))
        require(self.ncx or self.navigation, "缺少 EPUB 导航目录")
        labels = {}
        if self.ncx:
            nc = xml(z.read(self.ncx))
            for node in nc.iter("{*}navPoint"):
                link = node.find("{*}content")
                if link is not None:
                    labels.setdefault(
                        resolve(self.ncx, link.get("src")),
                        node.findtext("{*}navLabel/{*}text"),
                    )
        if self.navigation:
            for nav in xml(z.read(self.navigation)).iter(X + "nav"):
                if "toc" in nav.get("{" + EP + "}type", "").split():
                    for a in nav.iter(X + "a"):
                        h = a.get("href", "")
                        if h and not urlsplit(h).scheme:
                            labels.setdefault(
                                resolve(self.navigation, h),
                                "".join(a.itertext()).strip(),
                            )
        self.entries = []
        seen = set()
        for ref in self.pkg.find(O + "spine").findall(O + "itemref"):
            el = self.items[ref.get("idref")]
            if el.get("media-type") != "application/xhtml+xml":
                continue
            path = resolve(self.opf, el.get("href"))
            if path == self.navigation or path in seen:
                continue
            seen.add(path)
            self.entries.append(
                dict(
                    path=path,
                    href=quote(posixpath.relpath(path, self.folder or ".")),
                    id=el.get("id"),
                    title=labels.get(path) or path,
                )
            )

    def document(self, entry):
        return xml(self.z.read(entry["path"]))

    @staticmethod
    def paragraphs(doc):
        body = doc.find(X + "body")
        if body is None:
            return []
        return body.xpath(
            ".//h:p | .//h:div[not(.//h:p or .//h:div or .//h:section or .//h:blockquote or .//h:li)] | .//h:li[not(.//h:p or .//h:li or .//h:div)]",
            namespaces={"h": X[1:-1]},
        )

    def prepare(self, label):
        self.changed = {}
        self.by_path = {
            entry["path"]: self.items[entry["id"]] for entry in self.entries
        }
        self.pkg.set("version", "3.0")
        if self.old:
            for ref in self.pkg.find(O + "spine").findall(O + "itemref"):
                if ref.get("properties") == "duokan-page-fullscreen":
                    del ref.attrib["properties"]
        require(
            not any(e.get("media-overlay") for e in self.items.values()),
            "请选未配音的原版 EPUB。增量处理也请选同一本原书。",
        )
        require(
            not any(i.startswith("abs-") for i in self.items),
            "原书使用了保留的 abs- 资源名",
        )
        uid = uuid.uuid4().urn
        uidname = "abs-edition"
        self.pkg.set("unique-identifier", uidname)
        E.SubElement(self.meta, DC + "identifier", id=uidname).text = uid
        self.meta.find(DC + "title").text = label
        for node in list(self.meta):
            if node.get("property") == "dcterms:modified":
                self.meta.remove(node)
                continue
            if self.old:
                for a in list(node.attrib):
                    if a.startswith(O):
                        del node.attrib[a]
                if node.tag == O + "meta" and node.get("name") == "cover":
                    cover = self.items.get(node.get("content"))
                    if cover is not None and cover.get("media-type", "").startswith(
                        "image/"
                    ):
                        cover.set("properties", "cover-image")
                    self.meta.remove(node)
        E.SubElement(
            self.meta, O + "meta", property="dcterms:modified"
        ).text = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if self.ncx:
            nc = xml(self.z.read(self.ncx))
            for tag, attr in [
                ("dtb:uid", uid),
                (
                    "dtb:depth",
                    str(
                        max(
                            [1]
                            + [
                                len(list(n.iterancestors("{*}navPoint"))) + 1
                                for n in nc.iter("{*}navPoint")
                            ]
                        )
                    ),
                ),
            ]:
                e = nc.find(f".//*[@name='{tag}']")
                if e is not None:
                    e.set("content", attr)
            text = nc.find("{*}docTitle/{*}text")
            if text is not None:
                text.text = label
            for pt in nc.iter("{*}navPoint"):
                pt.attrib.pop("playOrder", None)
            self.changed[self.ncx] = dump(nc)
        if not self.navigation:
            doc = E.Element(X + "html", nsmap={None: X[1:-1], "epub": EP}, lang="zh-CN")
            E.SubElement(E.SubElement(doc, X + "head"), X + "title").text = "目录"
            toc = E.SubElement(
                E.SubElement(doc, X + "body"), X + "nav", {"{" + EP + "}type": "toc"}
            )

            def visit(node, parent):
                kids = node.findall("{*}navPoint")
                if not kids:
                    return
                ol = E.SubElement(parent, X + "ol")
                for pt in kids:
                    li = E.SubElement(ol, X + "li")
                    h = pt.find("{*}content").get("src")
                    link = quote(
                        posixpath.relpath(resolve(self.ncx, h), self.folder or ".")
                    )
                    if "#" in h:
                        link += "#" + h.split("#", 1)[1]
                    E.SubElement(li, X + "a", href=link).text = pt.findtext(
                        "{*}navLabel/{*}text"
                    )
                    visit(pt, li)

            visit(nc.find("{*}navMap"), toc)
            self.add(
                "abs-nav", "abs-nav.xhtml", "application/xhtml+xml", properties="nav"
            )
            self.changed[self.path("abs-nav.xhtml")] = dump(doc)

    def path(self, filename):
        return posixpath.join(self.folder, filename)

    def add(self, ident, href, mime, **attrs):
        require(self.path(href) not in self.names, "资源名冲突 " + href)
        E.SubElement(
            self.man,
            O + "item",
            id=ident,
            href=href,
            attrib={"media-type": mime, **attrs},
        )

    def duration(self, ms, ident=None):
        attrs = {"refines": "#" + ident} if ident else {}
        E.SubElement(
            self.meta, O + "meta", property="media:duration", attrib=attrs
        ).text = clock(ms)

    def legacy(self, path, raw):
        if path.endswith(".css"):
            # Drop broken local font, background and stylesheet references.
            def missing(m):
                h = m.group(1).strip(' "').strip("'")
                return (
                    not urlsplit(h).scheme
                    and not h.startswith("/")
                    and resolve(path, h) not in self.names
                )

            css = raw.decode("utf-8", errors="surrogateescape")

            def drop(m):
                links = list(re.finditer(r"url\(([^)]*)\)", m[0]))
                return "" if links and all(missing(t) for t in links) else m[0]

            css = re.sub(
                r"@import\s+url\([^)]+\)\s*;|@font-face\s*\{[^}]*\}", drop, css
            )
            css = re.sub(r"\bbackground-image\s*:\s*url\([^)]+\)\s*;", drop, css)
            css = re.sub(
                r",\s*url\(([^)]+)\)", lambda m: "" if missing(m) else m[0], css
            )
            return css.encode("utf8", errors="surrogateescape")
        if not path.lower().endswith((".html", ".xhtml", ".htm")):
            return raw
        raw = re.sub(rb"<!DOCTYPE html PUBLIC[^>]*>", b"<!DOCTYPE html>", raw)
        raw = re.sub(
            rb'<meta http-equiv="Content-Type" content="text/html; charset=utf-8"\s*/>',
            b'<meta charset="utf-8"/>',
            raw,
        )
        raw = re.sub(rb"<img (?![^>]*\balt=)", b'<img alt="" ', raw)
        if re.search(rb"<title\s*(?:/>|>\s*</title>)", raw):
            from xml.sax.saxutils import escape

            title = escape(posixpath.basename(path)).encode("utf8")
            raw = re.sub(
                rb"<title\s*(?:/>|>\s*</title>)",
                lambda m: b"<title>" + title + b"</title>",
                raw,
                count=1,
            )
        return raw.replace(b"preserveaspectratio=", b"preserveAspectRatio=").replace(
            b"viewbox=", b"viewBox="
        )

    def write(self, target, assets):
        with zipfile.ZipFile(target, "x", allowZip64=True) as out:
            out.writestr("mimetype", b"application/epub+zip")
            for e in self.z.infolist():
                name = e.filename
                if name in ("mimetype", self.opf) or e.is_dir():
                    continue
                raw = self.changed.pop(name, None)
                if raw is None:
                    raw = self.z.read(name)
                if self.old:
                    raw = self.legacy(name, raw)
                    if b"<svg" in raw and name in self.by_path:
                        item = self.by_path[name]
                        item.set(
                            "properties",
                            " ".join(
                                sorted(
                                    set(item.get("properties", "").split() + ["svg"])
                                )
                            ),
                        )
                out.writestr(name, raw, e.compress_type)
            for name, data in self.changed.items():
                out.writestr(name, data, zipfile.ZIP_DEFLATED)
            out.writestr(self.opf, dump(self.pkg), zipfile.ZIP_DEFLATED)
            for path in assets:
                out.write(path, self.path(path.name), zipfile.ZIP_STORED)


def verify(source, path, external=None):
    with zipfile.ZipFile(path) as z:
        require(z.testzip() is None, "ZIP 校验失败")
        p = Publication(z)
        seen = {}
        if external is not None:
            import json
            mapping = json.loads(z.read("META-INF/audiobooksync.json"))
            require(mapping == {k.removeprefix("OEBPS/"): v[0] for k, v in external.items()}, "音频映射异常")
        require(
            [e["path"] for e in p.entries] == [e["path"] for e in source.entries],
            "章节顺序发生变化",
        )
        durations = {
            m.get("refines"): millis(m.text)
            for m in p.meta.findall(O + "meta")
            if m.get("property") == "media:duration"
        }
        count = total = chapters = 0
        for e in p.entries:
            body = p.document(e).find(X + "body")
            original = source.document(e).find(X + "body")
            require(
                "".join(body.itertext()) == "".join(original.itertext()),
                "正文改变 " + e["path"],
            )
            mid = p.items[e["id"]].get("media-overlay")
            if not mid:
                continue
            chapters += 1
            ids = {v.get("id") for v in body.iter() if v.get("id")}
            smpath = resolve(p.opf, p.items[mid].get("href"))
            sm = xml(z.read(smpath))
            ms = 0
            for par in sm.iter(S + "par"):
                text, ident = par.find(S + "text").get("src").split("#", 1)
                require(
                    resolve(smpath, text) == e["path"] and ident in ids, "文字引用无效"
                )
                au = par.find(S + "audio")
                key = resolve(smpath, au.get("src"))
                if external is None:
                    z.getinfo(key)
                else:
                    require(key in external and key not in p.names, "外置资源无效 " + key)
                    start, stop = millis(au.get("clipBegin")), millis(au.get("clipEnd"))
                    _, first, last = external[key]
                    require(start == seen.get(key, first) and stop <= last, "音频边界异常 " + key)
                    seen[key] = stop
                delta = millis(au.get("clipEnd")) - millis(au.get("clipBegin"))
                require(delta > 0, "播放范围无效")
                ms += delta
                count += 1
            require(ms == durations["#" + mid] and ms > 0, "章节时长异常")
            total += ms
        if external is not None:
            require(seen == {k: v[2] for k,v in external.items()}, "音频缺失或结束时间错误")
        require(total == durations[None] and total > 0, "音频总时长异常")
        print(f"内部检查通过，配音 {chapters} 章、{count} 个片段，时长 {clock(total)}")
