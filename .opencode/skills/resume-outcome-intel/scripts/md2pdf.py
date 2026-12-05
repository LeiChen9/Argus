#!/usr/bin/env python3
"""md -> HTML -> PDF (zero-dependency).

本机无 pandoc，pip 装不上 markdown（网络受限），Chrome 在 /Applications。
用法: python3 md2pdf.py input.md output.pdf
"""
import html
import re
import subprocess
import sys
import tempfile
from pathlib import Path

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

CSS = """
body{font-family:'PingFang SC','Hiragino Sans GB',sans-serif;font-size:12px;line-height:1.65;
max-width:760px;margin:0 auto;color:#222}
h1{font-size:20px;border-bottom:2px solid #3b5cda;padding-bottom:6px}
h2{font-size:16px;border-bottom:1px solid #ccc;padding-bottom:4px;margin-top:28px}
h3{font-size:13.5px}
table{border-collapse:collapse;width:100%;font-size:11px;margin:10px 0}
th{background:#f0f2f8}
th,td{border:1px solid #bbb;padding:5px 7px;text-align:left;vertical-align:top}
blockquote{border-left:4px solid #3b5cda;margin:10px 0;padding:6px 14px;background:#f7f8fc;color:#333}
pre{background:#f4f4f4;padding:10px;border-radius:4px;white-space:pre-wrap;word-wrap:break-word;font-size:11px}
code{background:#f0f2f8;padding:1px 4px;border-radius:3px;font-size:11px}
a{color:#2b5cc0;word-break:break-all}
hr{border:none;border-top:1px solid #ccc}
"""


def inline(text: str) -> str:
    text = html.escape(text, quote=False)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', text)
    text = re.sub(
        r"https?://[^\s)><，。\"']+",
        lambda m: '<a href="%s">%s</a>' % (m.group(0), m.group(0)),
        text,
    )
    return text


def to_html(md: str) -> str:
    lines = md.splitlines()
    out, i, in_code = [], 0, False
    open_lists: list[str] = []

    def close_lists():
        while open_lists:
            out.append("</%s>" % open_lists.pop())

    while i < len(lines):
        line = lines[i]
        if line.strip().startswith("```"):
            close_lists()
            in_code = not in_code
            out.append("<pre>" if in_code else "</pre>")
            i += 1
            continue
        if in_code:
            out.append(html.escape(line))
            i += 1
            continue
        if line.startswith("###"):
            close_lists()
            out.append("<h3>%s</h3>" % inline(line.lstrip("# ")))
        elif line.startswith("##"):
            close_lists()
            out.append("<h2>%s</h2>" % inline(line.lstrip("# ")))
        elif line.startswith("#"):
            close_lists()
            out.append("<h1>%s</h1>" % inline(line.lstrip("# ")))
        elif line.strip() == "---":
            close_lists()
            out.append("<hr>")
        elif line.startswith(">"):
            close_lists()
            buf = []
            while i < len(lines) and lines[i].startswith(">"):
                text = lines[i].lstrip(">").lstrip()
                if text.startswith("- "):
                    if buf:
                        out.append("<p>%s</p>" % inline(" ".join(buf)))
                        buf = []
                    out.append(
                        "<ul style='margin:4px 0'><li>%s</li></ul>" % inline(text[2:])
                    )
                elif text:
                    buf.append(text)
                i += 1
            if buf:
                out.append("<p>%s</p>" % inline(" ".join(buf)))
            continue
        elif line.strip() and line.lstrip().startswith("- "):
            if not open_lists or open_lists[-1] != "ul":
                close_lists()
                open_lists.append("ul")
                out.append("<ul>")
            out.append("<li>%s</li>" % inline(line.lstrip()[2:]))
        elif re.match(r"^\s*\d+\. ", line):
            if not open_lists or open_lists[-1] != "ol":
                close_lists()
                open_lists.append("ol")
                out.append("<ol>")
            out.append("<li>%s</li>" % inline(re.sub(r"^\s*\d+\. ", "", line)))
        elif (
            "|" in line
            and i + 1 < len(lines)
            and re.match(r"^[\s|:\-]+$", lines[i + 1])
            and "---" in lines[i + 1]
        ):
            close_lists()
            header = [c.strip() for c in line.strip().strip("|").split("|")]
            i += 2
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            out.append("<table>")
            out.append(
                "<tr>%s</tr>" % "".join("<th>%s</th>" % inline(c) for c in header)
            )
            for row in rows:
                out.append(
                    "<tr>%s</tr>" % "".join("<td>%s</td>" % inline(c) for c in row)
                )
            out.append("</table>")
            continue
        elif line.strip():
            close_lists()
            out.append("<p>%s</p>" % inline(line))
        else:
            close_lists()
        i += 1
    close_lists()
    body = "".join(out)
    return (
        "<!doctype html><html><head><meta charset='utf-8'><title>report</title>"
        "<style>%s</style></head><body>%s</body></html>" % (CSS, body)
    )


def main():
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    with tempfile.NamedTemporaryFile("w", suffix=".html", encoding="utf-8", delete=False) as f:
        f.write(to_html(src.read_text(encoding="utf-8")))
        tmp = f.name
    subprocess.run(
        [
            CHROME,
            "--headless",
            "--disable-gpu",
            "--no-pdf-header-footer",
            "--print-to-pdf=%s" % dst,
            tmp,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    Path(tmp).unlink(missing_ok=True)
    print(dst, dst.exists() and dst.stat().st_size)


if __name__ == "__main__":
    main()
