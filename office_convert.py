"""One-shot headless PDF conversion via the stable LibreOfficeKit C interface.
Run only in the already confined office worker's child process.
"""

import ctypes as c
import os
import sys
from pathlib import Path

P, Text = c.c_void_p, c.c_char_p
Destroy = c.CFUNCTYPE(None, P)


class OfficeFunctions(c.Structure):
    _fields_ = [
        ("size", c.c_size_t),
        ("destroy", Destroy),
        ("load", c.CFUNCTYPE(P, P, Text)),
        ("error", c.CFUNCTYPE(Text, P)),
    ]


class DocumentFunctions(c.Structure):
    _fields_ = [
        ("size", c.c_size_t),
        ("destroy", Destroy),
        ("save", c.CFUNCTYPE(c.c_int, P, Text, Text, Text)),
    ]


def methods(handle, kind):
    table = c.cast(handle, c.POINTER(c.POINTER(kind))).contents.contents
    if table.size < c.sizeof(kind):
        raise RuntimeError("Incompatible LibreOfficeKit ABI")
    return table


def convert(fmt):
    if fmt not in ("docx", "xlsx", "pptx"):
        raise ValueError("Invalid format")
    program = Path(os.environ["AGENTOPS_OFFICE_HOME"]) / "lo/program"
    lo = c.CDLL(str(program / "libmergedlo.so"), mode=c.RTLD_GLOBAL)
    hook = lo.libreofficekit_hook_2
    hook.argtypes = [Text, Text]
    hook.restype = P
    office = hook(os.fsencode(program), Path("profile").resolve().as_uri().encode())
    if not office:
        raise RuntimeError("Cannot initialize Office")
    api = methods(office, OfficeFunctions)
    try:
        doc = api.load(office, Path("file." + fmt).resolve().as_uri().encode())
        if not doc:
            raise RuntimeError("Cannot import document")
        d = methods(doc, DocumentFunctions)
        try:
            if not d.save(
                doc, Path("file.pdf").resolve().as_uri().encode(), b"pdf", None
            ):
                raise RuntimeError("Cannot export PDF")
        finally:
            d.destroy(doc)
    finally:
        api.destroy(office)


if __name__ == "__main__":
    convert(sys.argv[1])
