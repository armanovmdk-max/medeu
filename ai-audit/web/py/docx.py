"""Word files without lxml: the part of python-docx that this program uses.

python-docx needs lxml, which has no build that a page may load. Reading gives the
same `tables` and `paragraphs`, writing accepts the same calls. `tests/test_web.py`
compares both directions with the real python-docx.
"""

from __future__ import annotations

import io
import sys
import types
import zipfile
from xml.sax.saxutils import escape, quoteattr

from defusedxml.ElementTree import fromstring

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_T = f"{{{W}}}"


# ---------- units, names of python-docx ----------
def Pt(n: float) -> int:
    return round(n * 12700)


class RGBColor(tuple):
    def __new__(cls, r: int, g: int, b: int) -> RGBColor:
        return super().__new__(cls, (r, g, b))


class WD_ORIENT:
    LANDSCAPE = "landscape"
    PORTRAIT = "portrait"


for _name, _values in {"docx.shared": {"Pt": Pt, "RGBColor": RGBColor}, "docx.enum": {}, "docx.enum.section": {"WD_ORIENT": WD_ORIENT}}.items():
    _m = types.ModuleType(_name)
    _m.__dict__.update(_values)
    sys.modules[_name] = _m
__path__: list[str] = []


# ---------- reading ----------
def _text(p) -> str:  # noqa: ANN001
    """Text of a paragraph the way python-docx gives it: runs and links, tabs, line breaks."""
    out = []
    for r in p:
        for run in ([r] if r.tag == f"{_T}r" else r.findall(f"{_T}r") if r.tag == f"{_T}hyperlink" else []):
            for x in run:
                t = x.tag
                if t == f"{_T}t":
                    out.append(x.text or "")
                elif t in (f"{_T}tab", f"{_T}ptab"):
                    out.append("\t")
                elif t == f"{_T}cr" or (t == f"{_T}br" and x.get(f"{_T}type", "textWrapping") == "textWrapping"):
                    out.append("\n")
                elif t == f"{_T}noBreakHyphen":
                    out.append("-")
    return "".join(out)


class _Cell:
    def __init__(self, text: str) -> None:
        self.text = text


class _Row:
    def __init__(self, cells: list[_Cell]) -> None:
        self.cells = cells


class _Paragraph:
    def __init__(self, text: str) -> None:
        self.text = text


class _Table:
    def __init__(self, tbl) -> None:  # noqa: ANN001
        self.rows: list[_Row] = []
        above: dict[int, _Cell] = {}
        for tr in tbl.findall(f"{_T}tr"):
            col = 0
            pr = tr.find(f"{_T}trPr")
            if pr is not None and (g := pr.find(f"{_T}gridBefore")) is not None:
                col = int(g.get(f"{_T}val", "0"))
            cells: list[_Cell] = []
            now: dict[int, _Cell] = {}
            for tc in tr.findall(f"{_T}tc"):
                pr, span, merged = tc.find(f"{_T}tcPr"), 1, False
                if pr is not None:
                    if (g := pr.find(f"{_T}gridSpan")) is not None:
                        span = int(g.get(f"{_T}val", "1"))
                    if (v := pr.find(f"{_T}vMerge")) is not None:
                        merged = v.get(f"{_T}val", "continue") == "continue"
                c = above[col] if merged and col in above else _Cell("\n".join(_text(p) for p in tc.findall(f"{_T}p")))
                for _ in range(span):  # a joined cell is given once for every column it covers
                    cells.append(c)
                    now[col] = c
                    col += 1
            above = now
            self.rows.append(_Row(cells))


class _Read:
    def __init__(self, path: str) -> None:
        with zipfile.ZipFile(path) as z:
            body = fromstring(z.read("word/document.xml")).find(f"{_T}body")
        if body is None:
            raise ValueError("no body")
        self.tables = [_Table(t) for t in body.findall(f"{_T}tbl")]
        self.paragraphs = [_Paragraph(_text(p)) for p in body.findall(f"{_T}p")]


# ---------- writing ----------
class _Font:
    size: int | None = None
    name: str | None = None

    def __init__(self) -> None:
        self.color = types.SimpleNamespace(rgb=None)


class _Run:
    def __init__(self, text: str) -> None:
        self.text, self.bold, self.font = text, None, _Font()

    def xml(self) -> str:
        p = ("<w:b/>" if self.bold else "") + (f'<w:color w:val="{bytes(self.font.color.rgb).hex().upper()}"/>' if self.font.color.rgb else "")
        if self.font.size:
            n = round(self.font.size / 6350)
            p += f'<w:sz w:val="{n}"/><w:szCs w:val="{n}"/>'
        clean = "".join(c for c in self.text if c in "\t\n" or c >= " ")
        body = "<w:br/>".join("<w:tab/>".join(f'<w:t xml:space="preserve">{escape(x)}</w:t>' for x in line.split("\t")) for line in clean.split("\n"))
        return f"<w:r>{f'<w:rPr>{p}</w:rPr>' if p else ''}{body}</w:r>"


class _Out:
    def __init__(self, text: str = "", style: str | None = None) -> None:
        self.style, self.runs = style, [_Run(text)] if text else []

    def add_run(self, text: str = "") -> _Run:
        self.runs.append(_Run(text))
        return self.runs[-1]

    def xml(self) -> str:
        return f"<w:p>{f'<w:pPr><w:pStyle w:val={quoteattr(self.style)}/></w:pPr>' if self.style else ''}{''.join(r.xml() for r in self.runs)}</w:p>"


class _OutCell:
    def __init__(self) -> None:
        self.paragraphs = [_Out()]

    @property
    def text(self) -> str:
        return "\n".join("".join(r.text for r in p.runs) for p in self.paragraphs)

    @text.setter
    def text(self, v: str) -> None:
        self.paragraphs = [_Out(v)]


class _OutTable:
    def __init__(self, rows: int, cols: int) -> None:
        self.cols = cols
        self.rows = [_Row([_OutCell() for _ in range(cols)]) for _ in range(rows)]  # type: ignore[misc]

    def add_row(self) -> _Row:
        self.rows.append(_Row([_OutCell() for _ in range(self.cols)]))  # type: ignore[misc]
        return self.rows[-1]

    def xml(self, width: int) -> str:
        w = width // max(1, self.cols)
        line = "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="C9D3DE"/>' for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
        out = [f'<w:tbl><w:tblPr><w:tblW w:w="{w * self.cols}" w:type="dxa"/><w:tblBorders>{line}</w:tblBorders><w:tblLook w:val="04A0" w:firstRow="1" w:lastRow="0" w:firstColumn="0" w:lastColumn="0" w:noHBand="0" w:noVBand="1"/></w:tblPr>',
               "<w:tblGrid>" + f'<w:gridCol w:w="{w}"/>' * self.cols + "</w:tblGrid>"]
        for i, r in enumerate(self.rows):
            out.append(f"<w:tr>{'<w:trPr><w:tblHeader/></w:trPr>' if i == 0 else ''}")
            for c in r.cells:
                shade = '<w:shd w:val="clear" w:color="auto" w:fill="E8EEF5"/>' if i == 0 else ""
                if i == 0:
                    for p in c.paragraphs:  # type: ignore[attr-defined]
                        for run in p.runs:
                            run.bold = True
                out.append(f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>{shade}</w:tcPr>{"".join(p.xml() for p in c.paragraphs)}</w:tc>')  # type: ignore[attr-defined]
            out.append("</w:tr>")
        return "".join(out) + "</w:tbl>"


_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


class _Write:
    def __init__(self) -> None:
        self.body: list[_Out | _OutTable] = []
        self.sections = [types.SimpleNamespace(orientation=WD_ORIENT.PORTRAIT, page_width=12240 * 635, page_height=15840 * 635, header=types.SimpleNamespace(paragraphs=[_Out()]))]
        self.styles = {"Normal": types.SimpleNamespace(font=_Font())}

    def add_paragraph(self, text: str = "") -> _Out:
        self.body.append(_Out(text))
        return self.body[-1]  # type: ignore[return-value]

    def add_heading(self, text: str, level: int = 1) -> _Out:
        self.body.append(_Out(text, f"Heading{level}" if level else "Title"))
        return self.body[-1]  # type: ignore[return-value]

    def add_table(self, rows: int, cols: int, style: str | None = None) -> _OutTable:
        self.body.append(_OutTable(rows, cols))
        return self.body[-1]  # type: ignore[return-value]

    def _styles(self) -> str:
        f = self.styles["Normal"].font
        name, size = quoteattr(f.name or "Arial"), round((f.size or Pt(11)) / 6350)

        def head(i: str, title: str, sz: int, before: int, level: int | None) -> str:
            lvl = "" if level is None else f'<w:outlineLvl w:val="{level}"/>'
            return (f'<w:style w:type="paragraph" w:styleId="{i}"><w:name w:val="{title}"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>'
                    f'<w:pPr><w:keepNext/><w:spacing w:before="{before}" w:after="80"/>{lvl}</w:pPr><w:rPr><w:b/><w:color w:val="1F5FAE"/><w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/></w:rPr></w:style>')
        return (f'{_DECL}<w:styles xmlns:w="{W}"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii={name} w:hAnsi={name} w:cs={name} w:eastAsia={name}/><w:sz w:val="{size}"/><w:szCs w:val="{size}"/><w:lang w:val="ru-RU"/></w:rPr></w:rPrDefault>'
                '<w:pPrDefault><w:pPr><w:spacing w:after="120"/></w:pPr></w:pPrDefault></w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>'
                + head("Title", "Title", 40, 0, None) + head("Heading1", "heading 1", 28, 280, 0) + head("Heading2", "heading 2", 23, 200, 1) + "</w:styles>")

    def save(self, out: io.BytesIO | str) -> None:
        s = self.sections[0]
        w, h = round(s.page_width / 635), round(s.page_height / 635)
        land = ' w:orient="landscape"' if s.orientation == WD_ORIENT.LANDSCAPE else ""
        body = "".join(x.xml(w - 1440) if isinstance(x, _OutTable) else x.xml() for x in self.body)
        ns = f'xmlns:w="{W}" xmlns:r="{_REL}"'
        kind = "application/vnd.openxmlformats-officedocument.wordprocessingml"
        rel = "http://schemas.openxmlformats.org/package/2006/relationships"
        files = {
            "[Content_Types].xml": f'{_DECL}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                                   f'<Override PartName="/word/document.xml" ContentType="{kind}.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="{kind}.styles+xml"/><Override PartName="/word/header1.xml" ContentType="{kind}.header+xml"/></Types>',
            "_rels/.rels": f'{_DECL}<Relationships xmlns="{rel}"><Relationship Id="rId1" Type="{_REL}/officeDocument" Target="word/document.xml"/></Relationships>',
            "word/_rels/document.xml.rels": f'{_DECL}<Relationships xmlns="{rel}"><Relationship Id="rId1" Type="{_REL}/styles" Target="styles.xml"/><Relationship Id="rId2" Type="{_REL}/header" Target="header1.xml"/></Relationships>',
            "word/styles.xml": self._styles(),
            "word/header1.xml": f"{_DECL}<w:hdr {ns}>{''.join(p.xml() for p in s.header.paragraphs)}</w:hdr>",
            "word/document.xml": f'{_DECL}<w:document {ns}><w:body>{body}<w:sectPr><w:headerReference w:type="default" r:id="rId2"/><w:pgSz w:w="{w}" w:h="{h}"{land}/><w:pgMar w:top="720" w:right="720" w:bottom="720" w:left="720" w:header="360" w:footer="360" w:gutter="0"/></w:sectPr></w:body></w:document>',
        }
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for name, text in files.items():
                z.writestr(name, text)


def Document(path: str | None = None):  # noqa: ANN201
    return _Read(path) if path else _Write()
