"""Install and validate the private, relocatable AgentOps office runtime."""

import hashlib
import json
import os
import platform
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
LOCK = json.loads((BASE / "office-runtime.json").read_text(encoding="utf8"))
ROOT = BASE / ".agentops" / "office" / LOCK["sha256"][:20]
MEDIA = BASE / "office-dist" / LOCK["name"]


def sha(path):
    with path.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def check_platform():
    if sys.platform != "linux" or platform.machine() != "x86_64":
        raise RuntimeError("此离线介质适用于 Linux x86_64")
    if sys.version_info[:2] != (3, 12):
        raise RuntimeError("此离线介质使用 CPython 3.12")
    if tuple(map(int, os.confstr("CS_GNU_LIBC_VERSION").split()[-1].split(".")[:2])) < (
        2,
        34,
    ):
        raise RuntimeError("需要 glibc 2.34 或更高版本")


def environment(root):
    """Only used by the converter / local font diagnostics, never the main server."""
    return dict(
        FONTCONFIG_FILE=str(root / "fonts.conf"),
        FONTCONFIG_PATH=str(root),
        SAL_USE_VCLPLUGIN="svp",
        SAL_DISABLE_OPENCL="1",
        SAL_DISABLESKIA="1",
        LD_LIBRARY_PATH=str(root / "lib") if glibc_native() else "",
    )


def glibc_native():
    return tuple(
        map(int, os.confstr("CS_GNU_LIBC_VERSION").split()[-1].split(".")[:2])
    ) >= (2, 36)


def verify(root):
    manifest = root / "FILES.json"
    if sha(manifest) != LOCK["manifest"]:
        raise RuntimeError("运行时清单校验失败")
    files = json.loads(manifest.read_text())
    actual = {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}
    if actual != set(files) | {"FILES.json"} or any(
        p.is_symlink() for p in root.rglob("*")
    ):
        raise RuntimeError("运行时文件集合与交付清单不符")
    for filename, digest in files.items():
        if sha(root / filename) != digest:
            raise RuntimeError("组件校验失败 " + filename)
    for prog in (
        "lo/program/soffice",
        "lo/program/soffice.bin",
        "lo/program/oosplash",
        "bin/fc-match",
    ):
        if not os.access(root / prog, os.X_OK):
            raise RuntimeError("运行时不可执行，请检查目录权限及 noexec 设置")
    for lang in LOCK["languages"]:
        if not (root / "tessdata" / (lang + ".traineddata")).is_file():
            raise RuntimeError("OCR 数据缺失 " + lang)


def probe(root):
    import tesserocr

    with tempfile.TemporaryDirectory() as d:
        env = dict(
            PATH="/usr/bin:/bin",
            HOME=d,
            LANG="C.UTF-8",
            TMPDIR=d,
            XDG_CACHE_HOME=d,
            **environment(root),
        )

        def run(*args):
            return subprocess.check_output(
                args, env=env, cwd=d, timeout=30, text=True
            ).strip()

        version = run(
            root / "lo/program/soffice",
            "-env:UserInstallation=" + Path(d).as_uri() + "/profile",
            "--headless",
            "--version",
        )
        if LOCK["libreoffice"] not in version:
            raise RuntimeError("LibreOffice 版本错误")
        print(version.split()[0], LOCK["libreoffice"])
        for face in LOCK["fonts"]:
            font = run(root / "bin/fc-match", "-f", "%{family}|%{file}", face)
            family, path = font.split("|", 1)
            if face not in family or not Path(path).resolve().is_relative_to(
                (root / "fonts").resolve()
            ):
                raise RuntimeError("字体未从应用私有目录加载 " + face + " " + font)
            print(face, Path(path).name)
    tess = str(root / "tessdata")
    if LOCK["tesseract"] not in tesserocr.tesseract_version():
        raise RuntimeError("OCR 引擎版本不符")
    for lang in LOCK["languages"]:
        with tesserocr.PyTessBaseAPI(path=tess, lang=lang) as engine:
            if lang not in engine.GetLoadedLanguages():
                raise RuntimeError("OCR 数据无法载入 " + lang)
    print("Tesseract", LOCK["tesseract"], " · ".join(LOCK["languages"]))


def install():
    check_platform()
    os.umask(0o077)
    ROOT.parent.mkdir(parents=True, exist_ok=True)
    if ROOT.is_symlink():
        raise RuntimeError("运行时根目录不能是符号链接")
    if ROOT.exists():
        verify(ROOT)
        probe(ROOT)
        print("已有同版本运行时，校验通过")
        return
    if not MEDIA.is_file() or sha(MEDIA) != LOCK["sha256"]:
        raise RuntimeError("离线介质不存在或校验失败，请核对 " + str(MEDIA))
    with tempfile.TemporaryDirectory(dir=ROOT.parent, prefix=".stage-") as stage:
        tmp = Path(stage)
        with tarfile.open(MEDIA, "r:xz") as tf:
            for entry in tf:
                if not (entry.isfile() or entry.isdir()):
                    raise RuntimeError("不允许的归档条目")
                tf.extract(entry, path=tmp, filter="data")
        verify(tmp)
        probe(tmp)
        os.rename(tmp, ROOT)
    print("已安装到", ROOT)


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        check_platform()
        verify(ROOT)
        probe(ROOT)
    else:
        install()
