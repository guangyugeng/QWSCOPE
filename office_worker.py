"""One-shot Office worker. Fixed filenames inside a per-request private directory."""

import ctypes as ct
import errno
import io
import json
import os
import re
import resource
import subprocess
import sys
import zipfile
from pathlib import Path

LIMIT = 20 * 1024 * 1024
MAX_ITEMS = 50000
MAX_PAGES = 300


def require(ok, msg):
    if not ok:
        raise Invalid(msg)


class Invalid(Exception):
    pass


def confine():
    for which, value in [
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_CPU, 45),
        (resource.RLIMIT_FSIZE, 96 << 20),
        (resource.RLIMIT_AS, 4096 << 20),
        (resource.RLIMIT_NOFILE, 256),
    ]:
        hard = resource.getrlimit(which)[1]
        ceiling = value if hard == resource.RLIM_INFINITY else min(hard, value)
        resource.setrlimit(which, (ceiling, ceiling))
    # Apply before importing parsers. Allow local IPC for headless LibreOffice.
    home = os.getenv("AGENTOPS_OFFICE_HOME")
    lib = ct.CDLL(str(Path(home) / "lib" / "libseccomp.so.2") if home else "libseccomp.so.2")
    lib.seccomp_init.restype = ct.c_void_p
    ctx = ct.c_void_p(lib.seccomp_init(0x7FFF0000))
    require(ctx.value, "无法建立沙箱")

    class Cmp(ct.Structure):
        _fields_ = [
            ("arg", ct.c_uint),
            ("op", ct.c_uint),
            ("a", ct.c_uint64),
            ("b", ct.c_uint64),
        ]

    for name in (
        "socket",
        "ptrace",
        "mount",
        "bpf",
        "process_vm_writev",
        "process_vm_readv",
        "io_uring_setup",
        "keyctl",
        "setns",
    ):
        n = lib.seccomp_syscall_resolve_name(name.encode())
        cmp = Cmp(0, 1, 1, 0)  # SCMP_CMP_NE, AF_UNIX
        require(
            n >= 0
            and lib.seccomp_rule_add_array(
                ctx, 0x50000 | errno.EPERM, n, int(name == "socket"), ct.byref(cmp)
            )
            == 0,
            "系统不支持沙箱策略",
        )
    require(lib.seccomp_load(ctx) == 0, "无法应用沙箱策略")
    lib.seccomp_release(ctx)


def guard_zip(raw, fmt):
    from defusedxml.ElementTree import fromstring

    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        files = z.infolist()
        require(
            len(files) <= 4000 and sum(i.file_size for i in files) <= 90 << 20,
            "压缩包解压后过大或内部文件过多",
        )
        require(len(set(z.namelist())) == len(files), "文档内有重名部件")
        require(
            dict(
                docx="word/document.xml",
                xlsx="xl/workbook.xml",
                pptx="ppt/presentation.xml",
            )[fmt]
            in z.namelist(),
            "文件内容与扩展名不一致",
        )
        for i in files:
            name = i.filename.lower()
            require(
                not (
                    i.flag_bits & 1
                    or name.startswith("/")
                    or ".." in name.split("/")
                    or "\\" in name
                    or any(
                        x in name
                        for x in (
                            "vbaproject",
                            "/activex/",
                            "/embeddings/",
                            "/externallinks/",
                            "/macrosheets/",
                            "/connections.xml",
                        )
                    )
                ),
                "不接受加密文档、宏、嵌入对象或外部数据连接",
            )
            if name.endswith((".rels", ".xml")):
                data = z.read(i)
                root = fromstring(data, forbid_dtd=True)
                if name.endswith(".rels"):
                    for rel in root:
                        if rel.get("TargetMode", "").lower() == "external":
                            require(
                                rel.get("Type", "").endswith("/hyperlink")
                                and re.match(
                                    r"(?i)^(https?://|mailto:)", rel.get("Target", "")
                                ),
                                "文档含外部资源，请先嵌入或移除外链",
                            )
                if name == "[content_types].xml":
                    require(b"macroenabled" not in data.lower(), "不接受宏文件")
                if name.startswith("xl/worksheets/"):
                    for f in root.iter(
                        "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}f"
                    ):
                        safe_formula(f.text or "")
                if name.startswith("word/"):
                    require(
                        not re.search(
                            rb"(?i)\b(DDEAUTO|INCLUDETEXT|INCLUDEPICTURE)\b", data
                        ),
                        "请移除文档外部字段",
                    )


def safe_formula(s):
    require(
        not re.search(
            r"(?i)\||\[|://|\\|\b(WEBSERVICE|HYPERLINK|RTD|DDE|CALL|REGISTER|IMAGE)\s*\(",
            s,
        ),
        "不支持外部引用或联网公式",
    )


def cell_value(s):
    require(len(s) <= 32767, "单元格内容超长")
    if s.startswith("="):
        safe_formula(s)
        return s
    if re.fullmatch(r"-?(?:0|[1-9]\d{0,13})(?:\.\d+)?", s) and len(s) <= 15:
        return float(s) if "." in s else int(s)
    return s or None


def word_paras(doc):
    from docx.table import Table

    def walk(obj):
        for child in obj.iter_inner_content():
            if isinstance(child, Table):
                seen = set()
                for row in child.rows:
                    for c in row.cells:
                        if c._tc not in seen:
                            seen.add(c._tc)
                            yield from walk(c)
            else:
                yield child

    yield from walk(doc)


def frames(shapes):
    for sh in shapes:
        if hasattr(sh, "shapes"):
            yield from frames(sh.shapes)
        elif sh.has_table:
            for row in sh.table.rows:
                for cell in row.cells:
                    if not cell.is_spanned:
                        yield cell.text_frame
        elif sh.has_text_frame:
            yield sh.text_frame


def replace_para(p, value):
    if hasattr(p, "hyperlinks"):
        require(not p.hyperlinks, "含超链接的段落请在原生编辑器修改")
    if p.runs:
        for r in p.runs:
            require(
                not r._r.xpath(
                    './/*[local-name()="drawing" or local-name()="fldChar"]'
                ),
                "含图片或动态域的段落请在原生编辑器修改",
            )
        p.runs[0].text = value
        for r in p.runs[1:]:
            r.text = ""
    else:
        p.text = value


def sections(s):
    return re.split(r"(?m)^---[ \t]*$", s.replace("\r", ""))


def add_ppt(prs, text):
    from pptx.dml.color import RGBColor
    from pptx.util import Pt

    for part in sections(text):
        blank = min(prs.slide_layouts, key=lambda l: len(l.placeholders))
        sl = prs.slides.add_slide(blank)
        w, h = prs.slide_width, prs.slide_height
        lines = part.strip().split("\n")
        bar = sl.shapes.add_shape(1, 0, 0, w, int(h * 0.018))
        bar.fill.solid()
        bar.fill.fore_color.rgb = RGBColor.from_string("1967A5")
        bar.line.fill.background()
        for title, txt, top, height in [
            (True, lines[0], 0.09, 0.21),
            (False, "\n".join(lines[1:]), 0.32, 0.60),
        ]:
            box = sl.shapes.add_textbox(
                int(0.07 * w), int(top * h), int(0.86 * w), int(height * h)
            )
            tf = box.text_frame
            tf.word_wrap = True
            tf.text = txt
            for p in tf.paragraphs:
                p.font.size = Pt(28 if title else 18)
                p.font.bold = title
                p.font.name = "Noto Sans CJK SC"
                p.font.color.rgb = RGBColor.from_string("143554" if title else "28475E")
                p.space_after = Pt(10)


def pdf_text(doc, text):
    for part in sections(text):
        page = doc.new_page()
        y = 62
        for j, line in enumerate(part.strip().expandtabs(4).split("\n")):
            sz = 17 if j == 0 else 11
            line = line or " "
            while line:
                if y > page.rect.height - 46:
                    page = doc.new_page()
                    y = 62
                n = max(1, int((page.rect.width - 95) // sz))
                page.insert_text(
                    (45, y),
                    line[:n],
                    fontname="china-s",
                    fontsize=sz,
                    color=(0.09, 0.20, 0.31),
                )
                y += sz * 1.65
                line = line[n:]
            y += 4


def pdf_blocks(page):
    for item in page.get_text("blocks", sort=True):
        if item[6] == 0 and item[4].strip():
            yield item[:4], item[4].strip()


def update_pdf(doc, changes):
    import pymupdf as f

    for n, page in enumerate(doc):
        todo = []
        for i, (coords, old) in enumerate(pdf_blocks(page)):
            key = f"{n}:{i}"
            if key not in changes:
                continue
            text = changes.pop(key)
            rect = f.Rect(coords)
            require(not page.rotation, "旋转页面请先转正后编辑")
            page.add_redact_annot(rect, fill=(1, 1, 1), cross_out=False)
            todo.append((rect, text, old))
        if todo:
            page.apply_redactions(images=0, graphics=0)
            for rect, text, old in todo:
                if not text.strip():
                    continue
                size = min(32, rect.height / max(1, len(old.splitlines())) * 0.79)
                while size >= 5:
                    if (
                        page.insert_textbox(
                            rect, text, fontname="china-s", fontsize=size
                        )
                        >= 0
                    ):
                        break
                    size -= 0.5
                else:
                    raise Invalid("新文字无法放入原文本框，请缩短文字或追加新页")


def operation(fmt, raw, spec):
    import pymupdf as f

    changes = dict(spec.get("changes", {}))
    append = spec.get("text", "")
    edit = bool(changes or append or spec.get("note"))
    items = []
    labels = []

    def item(key, group, label, value):
        require(len(items) < MAX_ITEMS, "可编辑项超过 5 万，请拆分文档")
        items.append([key, group, label, value])

    buf = io.BytesIO()
    if fmt != "pdf" and raw:
        guard_zip(raw, fmt)
    if fmt == "docx":
        from docx import Document
        from docx.oxml.ns import qn

        doc = Document(io.BytesIO(raw)) if raw else Document()
        for i, p in enumerate(word_paras(doc)):
            if str(i) in changes:
                replace_para(p, changes.pop(str(i)))
        if append:
            for i, line in enumerate(append.splitlines()):
                if not raw and i == 0:
                    paragraph = doc.add_heading(line, 0)
                elif line.startswith("## "):
                    paragraph = doc.add_heading(line[3:], 1)
                else:
                    paragraph = doc.add_paragraph(line)
                if not raw:
                    for run in paragraph.runs:
                        face = (
                            "Noto Sans CJK SC"
                            if i == 0 or line.startswith("## ")
                            else "Noto Serif CJK SC"
                        )
                        run.font.name = face
                        run._element.get_or_add_rPr().get_or_add_rFonts().set(
                            qn("w:eastAsia"), face
                        )
        labels = ["正文与表格"]
        for i, p in enumerate(word_paras(doc)):
            item(str(i), 0, "段落 " + str(i + 1), p.text)
        if edit:
            doc.save(buf)
    elif fmt == "xlsx":
        from datetime import date, datetime

        from openpyxl import Workbook, load_workbook
        from openpyxl.cell.cell import MergedCell
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter

        book = load_workbook(io.BytesIO(raw), rich_text=True) if raw else Workbook()
        if not raw:
            book.active.title = "数据"
        sh = spec.get("group", 0)
        require(0 <= sh < len(book.worksheets), "工作表不存在")
        for n, ws in enumerate(book.worksheets):
            labels.append(ws.title)
            for key in list(changes):
                if key.startswith(f"{n}:"):
                    addr = key.split(":", 1)[1]
                    require(
                        re.fullmatch("[A-Z]{1,3}[1-9][0-9]{0,6}", addr),
                        "请使用 A1 格式坐标",
                    )
                    cell = ws[addr]
                    require(
                        cell.column <= 16384 and not isinstance(cell, MergedCell),
                        "不能写入合并单元格的从属位置",
                    )
                    cell.value = cell_value(changes.pop(key))
            if append and n == sh:
                for line in append.splitlines():
                    vals = line.split("\t")
                    require(len(vals) <= 16384, "超出表格列数")
                    ws.append([cell_value(s) for s in vals])
            if not raw:
                ws.freeze_panes = "A2"
                ws.sheet_properties.pageSetUpPr.fitToPage = True
                ws.page_setup.fitToWidth = 1
                ws.page_setup.fitToHeight = 0
                ws.page_setup.orientation = "landscape"
                ws.page_setup.paperSize = ws.PAPERSIZE_A4
                ws.print_title_rows = "1:1"
                for c in ws[1]:
                    c.font = Font(color="FFFFFF", bold=True)
                    c.fill = PatternFill("solid", fgColor="195E92")
                    ws.column_dimensions[get_column_letter(c.column)].width = 22
                ws.auto_filter.ref = ws.dimensions
            for _, c in sorted(ws._cells.items()):
                if c.value is not None:
                    value = c.value
                    if isinstance(value, (date, datetime)):
                        value = value.isoformat()
                    item(f"{n}:{c.coordinate}", n, c.coordinate, str(value))
        if edit:
            book.save(buf)
    elif fmt == "pptx":
        from pptx import Presentation

        prs = Presentation(io.BytesIO(raw)) if raw else Presentation()
        if append:
            add_ppt(prs, append)
        for n, sl in enumerate(prs.slides):
            labels.append(f"幻灯片 {n + 1}")
            for i, tf in enumerate(frames(sl.shapes)):
                for j, p in enumerate(tf.paragraphs):
                    key = f"{n}:{i}:{j}"
                    if key in changes:
                        replace_para(p, changes.pop(key))
                    item(key, n, f"文本框 {i + 1} · {j + 1}", p.text)
        if edit:
            prs.save(buf)
    else:
        require(not raw or raw.startswith(b"%PDF-"), "PDF 文件头无效")
        pdf = f.open(stream=raw, filetype="pdf") if raw else f.open()
        require(not pdf.needs_pass, "请先解除 PDF 密码")
        require(not pdf.is_repaired, "PDF 已损坏，请先修复")
        if changes:
            update_pdf(pdf, changes)
        if append:
            pdf_text(pdf, append)
        if spec.get("note"):
            n = spec["group"]
            require(0 <= n < len(pdf), "页码不存在")
            page = pdf[n]
            note = spec["note"]
            x, y = note["x"], note["y"]
            w, h = page.cropbox.width, page.cropbox.height
            rect = f.Rect(w * x, h * y, w - 8, h - 8)
            require(
                page.insert_textbox(
                    rect,
                    note["text"],
                    fontname="china-s",
                    fontsize=12,
                    color=(0.07, 0.23, 0.57),
                )
                >= 0,
                "批注超出页面，请调整位置",
            )
        require(0 < len(pdf) <= MAX_PAGES, "文档为空或超过 300 页")
        for n, page in enumerate(pdf):
            labels.append(f"第 {n + 1} 页")
            for i, (_, text) in enumerate(pdf_blocks(page)):
                item(f"{n}:{i}", n, f"文本块 {i + 1}", text)
        if edit:
            pdf.save(buf, garbage=4, deflate=True)
    require(not changes, "编辑位置已变化，请刷新")
    data = buf.getvalue() if edit else raw
    require(0 < len(data) <= LIMIT, "生成文件超过 20 MiB 或内容为空")
    require(
        len(labels) <= MAX_PAGES and sum(len(s[-1]) for s in items) <= 1500000,
        "文档超过 300 个分组或 150 万字，请分拆后处理",
    )
    return data, dict(labels=labels, items=items)


def sheet_preview(doc, meta):
    """Paginated row and column groups without evaluating formulas."""
    from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

    sheets = [{} for _ in meta["labels"]]
    for _, n, label, value in meta["items"]:
        row, col = coordinate_to_tuple(label)
        sheets[n].setdefault((col - 1) // 6, {}).setdefault(row, {})[(col - 1) % 6] = (
            value
        )
    for name, bands in zip(meta["labels"], sheets):
        if not bands:
            pdf_text(doc, name + "\n空工作表")
        for band, rows in sorted(bands.items()):
            y = 900
            for row, values in sorted(rows.items()):
                cols = {
                    k: [
                        t[i : i + 12]
                        for t in value.splitlines()
                        for i in range(0, len(t), 12)
                    ]
                    for k, value in values.items()
                }
                height = max(1, max(map(len, cols.values())))
                start = 0
                while start < height:
                    if y > 795:
                        require(len(doc) < MAX_PAGES, "表格预览超限，请拆分工作簿")
                        page = doc.new_page(width=800, height=842)

                        def draw(x, y, t, size=9, white=False):
                            page.insert_text(
                                (x, y),
                                str(t),
                                fontname="china-s",
                                fontsize=size,
                                color=(1, 1, 1) if white else (0.09, 0.2, 0.31),
                            )

                        draw(24, 33, name + "  ·  工作表内容", 14)
                        page.draw_rect(
                            (24, 48, 776, 70), color=None, fill=(0.12, 0.32, 0.48)
                        )
                        for k in range(6):
                            draw(
                                80 + k * 116,
                                63,
                                get_column_letter(band * 6 + k + 1),
                                10,
                                True,
                            )
                        y = 70
                    count = min(height - start, int((820 - y - 8) // 13))
                    bottom = y + 8 + count * 13
                    page.draw_rect(
                        (24, y, 776, bottom),
                        color=(0.86, 0.89, 0.93),
                        width=0.5,
                        fill=(0.96, 0.98, 1) if row % 2 else (1, 1, 1),
                    )
                    draw(29, y + 13, row)
                    for k, parts in cols.items():
                        for j, part in enumerate(parts[start : start + count]):
                            draw(80 + k * 116, y + 14 + j * 13, part)
                    y = bottom
                    start += count


def preview(fmt, data, meta):
    import pymupdf as f

    if fmt == "pdf":
        return data, "PDF 原页"
    home = os.getenv("AGENTOPS_OFFICE_HOME")
    binary = os.getenv("OFFICE_SOFFICE")
    root = Path(home) if home else None
    converter = Path(__file__).resolve().with_name("office_convert.py")
    if (home or binary) and os.environ.get("OFFICE_LAYOUT") != "text":
        env = dict(
            os.environ,
            FONTCONFIG_FILE=str(root / "fonts.conf"),
            FONTCONFIG_PATH=str(root),
            SAL_USE_VCLPLUGIN="svp",
            SAL_DISABLE_OPENCL="1",
            SAL_DISABLESKIA="1",
            XDG_CACHE_HOME=str(Path.cwd() / "cache"),
            LD_LIBRARY_PATH=str(root / "lib")
            if os.environ["OFFICE_NATIVE_LIBS"] == "1"
            else "",
        ) if home else None

        path = Path("file." + fmt)
        path.write_bytes(data)
        profile = Path("profile").resolve()
        user = profile / "user"
        user.mkdir(parents=True)
        (user / "registrymodifications.xcu").write_text(
            '<oor:items xmlns:oor="http://openoffice.org/2001/registry"><item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item></oor:items>'
        )
        try:
            subprocess.run(
                [sys.executable, "-I", "-B", str(converter), fmt] if home else [
                    binary, "-env:UserInstallation=" + profile.as_uri(), "--headless",
                    "--norestore", "--nodefault", "--nolockcheck", "--convert-to",
                    "pdf", "--outdir", ".", str(path),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                timeout=35,
                check=True,
            )
            pdf = Path("file.pdf").read_bytes()
            if (
                0 < len(pdf) <= 32 << 20
                and 0 < len(f.open(stream=pdf, filetype="pdf")) <= MAX_PAGES
            ):
                return pdf, "LibreOffice 排版"
        except (OSError, subprocess.SubprocessError, ValueError, RuntimeError):
            pass
    # Keep an offline, clearly labelled content view without a system office suite.
    doc = f.open()
    if fmt == "xlsx":
        sheet_preview(doc, meta)
        return doc.tobytes(garbage=3, deflate=True), "表格内容预览（公式未计算）"
    groups = [[] for _ in meta["labels"]]
    for _, n, label, text in meta["items"]:
        groups[n].append(text)
    for label, lines in zip(meta["labels"], groups):
        pdf_text(doc, label + "\n" + "\n".join(lines))
        require(len(doc) <= MAX_PAGES, "内容预览超过 300 页，请拆分或启用 LibreOffice")
    return doc.tobytes(garbage=3, deflate=True), "文字预览（未保留版式）"


def main():
    import pymupdf as f

    spec = json.loads(Path("request.json").read_text())
    raw = Path("input").read_bytes()
    if "render" in spec:
        doc = f.open(stream=raw, filetype="pdf")
        page = doc[spec["render"]]
        k = min(2, 1500 / max(1, page.rect.width, page.rect.height))
        pic = page.get_pixmap(matrix=f.Matrix(k, k), alpha=False)
        Path("page.png").write_bytes(pic.tobytes("png"))
        if spec.get("ocr"):
            if os.getenv("AGENTOPS_OFFICE_HOME"):
                import tesserocr
                from PIL import Image

                root = Path(os.environ["AGENTOPS_OFFICE_HOME"])
                languages = "chi_sim+chi_tra+eng"
                tess = root / "tessdata"
                with tesserocr.PyTessBaseAPI(path=str(tess), lang=languages) as engine:
                    require(
                        set(languages.split("+")) <= set(engine.GetLoadedLanguages()),
                        "应用 OCR 语言包不完整，请校验运行时",
                    )
                    with Image.open("page.png") as img:
                        engine.SetImage(img)
                        content = engine.GetUTF8Text().strip()
            else:
                import shutil

                binary = shutil.which("tesseract")
                require(binary, "当前主机未安装 Tesseract，无法识别扫描文字")
                langs = (
                    subprocess.run(
                        [binary, "--list-langs"], capture_output=True, timeout=5, check=True
                    )
                    .stdout.decode()
                    .splitlines()
                )
                languages = "+".join(x for x in ["chi_sim", "eng"] if x in langs)
                require(languages, "请安装 Tesseract 简体中文或英文语言包")
                subprocess.run(
                    [binary, "page.png", "scan", "-l", languages],
                    timeout=30,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=True,
                )
                content = Path("scan.txt").read_text().strip()
            require(len(content) <= 100000, "单页文字过多，请先裁切页面")
            return dict(text=content, languages=languages)
        return {"ok": True}
    data, meta = operation(spec["fmt"], raw, spec)
    pdf, mode = preview(spec["fmt"], data, meta)
    count = len(f.open(stream=pdf, filetype="pdf"))
    require(0 < count <= MAX_PAGES and len(pdf) <= 32 << 20, "预览文件超限")
    Path("output").write_bytes(data)
    if spec["fmt"] != "pdf":
        Path("preview").write_bytes(pdf)
    return dict(meta, mode=mode, pages=count)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        confine()
        result = main()
    except Invalid as exc:
        result = {"error": str(exc)}
    except (OSError, ImportError):
        result = {
            "error": "请检查 AgentOps 办公运行时、离线依赖及资源限制",
            "system": True,
        }
    except Exception:
        result = {"error": "无法解析该文件或编辑内容，请检查格式、密码及文件完整性"}
    Path("result.json").write_text(json.dumps(result, ensure_ascii=False))
