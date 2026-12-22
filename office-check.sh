#!/bin/sh
set -eu
cd "$(dirname "$0")"
export PYTHONUTF8=1
.venv/bin/python - <<'PY'
import shutil,ctypes,os
from office_api import execute_worker
ctypes.CDLL("libseccomp.so.2")
print("文档进程模式",os.getenv("OFFICE_ISOLATION","process"))
print("排版程序",shutil.which("soffice") or shutil.which("libreoffice") or "未安装，使用内容预览")
print("本地 OCR",shutil.which("tesseract") or "未安装")
for f in ("docx","xlsx","pptx","pdf"):
    data,meta,pdf=execute_worker(b"",{"fmt":f,"text":"周报\n事项\t进度\n归档\t完成"})
    page=execute_worker(pdf or data, {"render":0})
    if not page.startswith(b"\x89PNG") or not meta["items"]:
        raise SystemExit("预览检查失败")
    print(f,len(data),"字节",meta["mode"],meta["pages"],"页")
    if os.getenv("OFFICE_REQUIRE_LAYOUT")=="1" and f!="pdf" and not meta["mode"].startswith("LibreOffice"):
        raise SystemExit("排版校验未通过，请检查 LibreOffice、字体、隔离配置和资源上限")
PY
