"""Uses real uploads, authenticates through the application and reopens downloads."""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import server as s


class Office(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(
            os.environ,
            WORKERS="0",
            CONFIG=self.temp.name + "/cfg",
            OFFICE_LAYOUT="text", OFFICE_ISOLATION="process",
        )
        self.env.start()
        self.old = s.DB
        s.DB = self.temp.name + "/test.db"
        Path(os.environ["CONFIG"]).write_text("{}")
        self.c = TestClient(s.app).__enter__()
        with s.db() as con:
            self.h = [
                {"Authorization": "Bearer " + s.issue(con, t, u, 0)}
                for t, u in [("a", "a"), ("a", "b"), ("b", "a")]
            ]

    def tearDown(self):
        self.c.__exit__(None, None, None)
        self.env.stop()
        s.DB = self.old
        self.temp.cleanup()

    def call(self, url, body=None, code=200, user=0, method="", **kw):
        r = self.c.request(
            method or ("POST" if body is not None or "content" in kw else "GET"),
            "/api/office/" + url,
            headers=self.h[user],
            json=body,
            **kw,
        )
        self.assertEqual(r.status_code, code, r.content[:400])
        if r.headers["content-type"].startswith("application/json"):
            return r.json()
        return r.content

    def test_roundtrips(self):
        import pymupdf as f
        from docx import Document
        from openpyxl import load_workbook
        from pptx import Presentation

        for fmt in ("docx", "xlsx", "pptx", "pdf"):
            with self.subTest(fmt=fmt):
                body = "工作计划\n陈林\n周三"
                if fmt == "xlsx":
                    body = "负责人\t数量\n陈林\t30\n合计\t=SUM(B2:B2)"
                fid = self.call("new", dict(name="会议", fmt=fmt, text=body))["id"]
                original = self.call(fid + "/download")
                new = self.call("upload?name=合同." + fmt, content=original)["id"]
                self.assertEqual(self.call(new + "/download"), original)
                row = self.call(new)
                key = next(x[0] for x in row["items"] if x[-1] == "陈林")
                self.assertTrue(self.call(new + "/page").startswith(b"\x89PNG"))
                self.assertTrue(
                    self.call(new + "/download?pdf=true").startswith(b"%PDF")
                )
                self.call(
                    new + "/edit", dict(base=1, changes={key: "何川"}, text="追加内容")
                )
                self.call(new + "/edit", dict(base=1, text="冲突"), 409)
                self.assertEqual(self.call(new + "/download?rev=1"), original)
                updated = self.call(new + "/download")
                self.assertNotEqual(original, updated)
                file = io.BytesIO(updated)
                if fmt == "docx":
                    doc = Document(file)
                    self.assertEqual(doc.paragraphs[1].text, "何川")
                    self.assertEqual(doc.paragraphs[-1].text, "追加内容")
                if fmt == "xlsx":
                    ws = load_workbook(file).active
                    self.assertEqual(
                        [ws[x].value for x in ["A2", "B2", "B3", "A4"]],
                        ["何川", 30, "=SUM(B2:B2)", "追加内容"],
                    )
                if fmt == "pptx":
                    slides = Presentation(file).slides
                    self.assertEqual(len(slides), 2)
                    self.assertIn(
                        "何川",
                        "".join(
                            sh.text for sh in slides[0].shapes if sh.has_text_frame
                        ),
                    )
                if fmt == "pdf":
                    pdf = f.open(stream=updated, filetype="pdf")
                    self.assertIn("何川", pdf[0].get_text())
                    self.assertNotIn("陈林", pdf[0].get_text())
                    self.assertEqual(len(pdf), 2)
                    self.assertIn("追加内容", pdf[1].get_text())
                self.call(new + "/restore?rev=1&base=2", {})
                self.assertEqual(self.call(new + "/download"), original)
                self.assertEqual(len(self.call(new)["versions"]), 3)
                self.call(new + "?base=3", method="DELETE")
                self.call(new, code=404)

    def test_guards(self):
        self.assertEqual(self.c.get("/api/office/list").status_code, 401)
        fid = self.call("new", dict(fmt="pdf", name="test", text="示例"))["id"]
        for user in [1, 2]:
            self.assertEqual(self.call("list", user=user)["files"], [])
            for suffix in ["", "/download", "/page"]:
                self.call(fid + suffix, code=404, user=user)
            self.call(fid + "/edit", dict(base=1, text="a"), 404, user)
            self.call(fid + "?base=1", code=404, user=user, method="DELETE")
        self.call(fid + "/page?n=2", code=404)
        self.call("upload?name=old.doc", code=415, content=b"aa")
        self.call("upload?name=broken.docx", code=422, content=b"aa")
        self.call("upload?name=broken.pdf", code=422, content=b"aa")
        self.call(
            "new", dict(name="bad", fmt="xlsx", text='=WEBSERVICE("example")'), 422
        )
        self.call(fid + "/edit", dict(base=1, note=dict(x=0.12, y=0.2, text="通过")))
        self.assertIn("通过", str(self.call(fid)["items"]))
        self.call(fid + "/draft", dict(rev=2, goal="总结", excerpt="会议"), 409)

    def test_draft(self):
        fid = self.call("new", dict(fmt="pdf", name="纪要", text="会议"))["id"]
        Path(os.environ["CONFIG"]).write_text(
            json.dumps(
                {
                    "a": {
                        "gateway": {
                            "url": "https://127.0.0.1/v1",
                            "models": {"Qwen-Reason-local": "qb"},
                        }
                    }
                }
            )
        )
        with s.db() as con:
            con.execute(
                "insert into docs values(?,?,?,?,?,?)",
                (s.uid(), "a", "a", "知识库", "会议", "不可混入会议资料"),
            )
        key = self.call(fid + "/draft", dict(rev=1, goal="总结", excerpt="会议甲"))[
            "id"
        ]
        with patch.object(s, "generate", return_value=("草稿已完成", 7)) as generate:
            self.assertTrue(s.work())
            out = self.c.get("/api/job/" + key, headers=self.h[0]).json()
            self.assertEqual(out["status"], "done", out.get("output"))
            self.assertEqual(out["output"].strip(), "草稿已完成")
            self.assertNotIn("不可混入", str(generate.call_args))
            self.assertIn("会议甲", str(generate.call_args))
        with s.db() as con:
            self.assertEqual(
                con.execute(
                    "select agent from tg_calls where task=?", (key,)
                ).fetchone()[0],
                "日常办公智能体",
            )

    def test_external_documents(self):
        from docx import Document
        from openpyxl import Workbook, load_workbook
        from pptx import Presentation
        from pptx.util import Inches

        def upload(obj, suffix):
            buf = io.BytesIO()
            obj.save(buf)
            return self.call("upload?name=外部资料." + suffix, content=buf.getvalue())[
                "id"
            ]

        d = Document()
        d.add_paragraph("计划").runs[0].bold = True
        d.add_table(rows=1, cols=2).cell(0, 1).text = "日期待定"
        fid = upload(d, "docx")
        idx = next(i[0] for i in self.call(fid)["items"] if i[-1] == "日期待定")
        self.call(fid + "/edit", dict(base=1, changes={idx: "周三"}))
        check = Document(io.BytesIO(self.call(fid + "/download")))
        self.assertTrue(check.paragraphs[0].runs[0].bold)
        self.assertEqual(check.tables[0].cell(0, 1).text, "周三")
        w = Workbook()
        w.active.title = "计划"
        w.active["A1"] = 80
        w.create_sheet("验收")["B3"] = "张三"
        fid = upload(w, "xlsx")
        self.call(fid + "/edit", dict(base=1, changes={"1:B3": "王五", "1:C5": "=1+1"}))
        data = load_workbook(io.BytesIO(self.call(fid + "/download")))
        self.assertEqual(data["验收"]["B3"].value, "王五")
        self.assertEqual(data["验收"]["C5"].value, "=1+1")
        self.assertEqual(data["计划"]["A1"].value, 80)
        slide = Presentation()
        sl = slide.slides.add_slide(slide.slide_layouts[6])
        sl.shapes.add_table(
            2, 2, Inches(1), Inches(1), Inches(6), Inches(2)
        ).table.cell(1, 1).text = "提交"
        fid = upload(slide, "pptx")
        idx = next(i[0] for i in self.call(fid)["items"] if i[-1] == "提交")
        self.call(fid + "/edit", dict(base=1, changes={idx: "完成"}))
        check = Presentation(io.BytesIO(self.call(fid + "/download")))
        self.assertEqual(check.slides[0].shapes[0].table.cell(1, 1).text, "完成")

    def test_scanned_pdf(self):

        import pymupdf as f

        src = f.open()
        p = src.new_page()
        p.insert_text((48, 180), "Hello Office 2026", fontsize=34)
        scan = f.open()
        scan.new_page().insert_image(p.rect, stream=p.get_pixmap().tobytes())
        fid = self.call("upload?name=scan.pdf", content=scan.tobytes())["id"]
        self.assertEqual(self.call(fid)["items"], [])
        self.assertTrue(self.call(fid + "/page").startswith(b"\x89PNG"))
        result = self.call(fid + "/ocr?rev=1&n=1", {})
        self.assertIn("Office", result["text"])
        self.assertIn("chi_sim", result["languages"])
        self.call(fid + "/edit", dict(base=1, note=dict(x=0.1, y=0.5, text="核对")))
        self.assertIn("核对", str(self.call(fid)["items"]))

    def test_chinese_scan(self):
        import pymupdf as f
        from PIL import Image, ImageDraw, ImageFont

        import office_runtime

        image = Image.new("RGB", (1400, 550), "white")
        font = ImageFont.truetype(
            str(office_runtime.ROOT / "fonts/NotoSansCJK-Regular.ttc"), 70, index=2
        )
        ImageDraw.Draw(image).text(
            (100, 135), "中文办公文档测试", font=font, fill="black"
        )
        data = io.BytesIO()
        image.save(data, "PNG")
        scan = f.open()
        page = scan.new_page(width=700, height=275)
        page.insert_image(page.rect, stream=data.getvalue())
        fid = self.call("upload?name=中文扫描件.pdf", content=scan.tobytes())["id"]
        self.assertEqual(self.call(fid)["items"], [])
        ocr = self.call(fid + "/ocr?rev=1&n=1", {})
        self.assertIn("中文办公文档测试", "".join(ocr["text"].split()))
