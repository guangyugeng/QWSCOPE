#!/bin/sh
set -eu
cd "$(dirname "$0")"
export PYTHONUTF8=1
if [ "${1:-}" != "--smoke" ]; then
    .venv/bin/python office_runtime.py --check
fi
.venv/bin/python - <<'PY'
import os
import pymupdf as f
from office_api import execute_worker
from office_runtime import ROOT
print("AgentOps 私有运行时",ROOT)
print("文档进程模式",os.getenv("OFFICE_ISOLATION","process"))
os.environ["OFFICE_LAYOUT"]="auto"
for fmt in ("docx","xlsx","pptx","pdf"):
    data,meta,pdf=execute_worker(b"",{"fmt":fmt,"text":"办公文档测试\n事项\t进度\n归档\t完成"})
    page=execute_worker(pdf or data, {"render":0})
    if not page.startswith(b"\x89PNG") or not meta["items"]:
        raise SystemExit("预览检查失败")
    print(fmt,len(data),"字节",meta["mode"],meta["pages"],"页",flush=True)
    if fmt!="pdf" and not meta["mode"].startswith("LibreOffice"):
        raise SystemExit("应用内 LibreOffice 排版未完成，请检查私有组件、隔离配置和资源上限")
    if fmt!="pdf":
        with f.open(stream=pdf,filetype="pdf") as d:
            body="".join(p.get_text() for p in d)
            if "办公文档测试" not in "".join(body.split()):
                raise SystemExit("排版输出未保留中文标题")
            fonts={font[3] for p in d for font in p.get_fonts()}
            if not any("Noto" in font and "CJK" in font for font in fonts):
                raise SystemExit("未检测到内置中文字体")
            print("字体",", ".join(sorted(fonts)))
PY
.venv/bin/python -m unittest -q test_office.Office.test_chinese_scan
