"""Fixed office operations on a dedicated, network-denied AgentScope workspace."""
import json
import os
import secrets
from contextlib import aclosing

from opensandbox.models.filesystem import WriteEntry

from offline import check_sources


def validate(cfg):
    image = cfg.get("officeImage")
    if not isinstance(image, str) or not image:
        raise ValueError("officeImage is required")
    check_sources({"OCI": [image]}, {"OCI": image})


async def process(ws, worker, raw, spec):
    folder = "/tmp/agentops-" + secrets.token_hex(16)
    backend = ws.get_backend()

    async def command(argv, timeout=10):
        result = await backend.exec_shell(argv, cwd="/tmp", timeout=timeout)
        if result.exit_code:
            raise RuntimeError("office operation failed")

    async def read(name, cap):
        data = bytearray()
        chunks = await ws.files.read_bytes_stream(folder + "/" + name)
        async with aclosing(chunks):
            async for chunk in chunks:
                if len(data) + len(chunk) > cap:
                    raise ValueError("office output too large")
                data.extend(chunk)
        return bytes(data)

    await command(["mkdir", "-m", "700", folder])
    try:
        await ws.files.write_files([
            WriteEntry(path=folder + "/" + name, data=data, mode=600)
            for name, data in [
                ("worker.py", worker.read_bytes()), ("input", raw),
                ("request.json", json.dumps(spec, ensure_ascii=False).encode()),
            ]
        ])
        # No user-supplied names, text or environment variables in the shell.
        layout = "" if os.getenv("OFFICE_LAYOUT") == "text" else (
            'export OFFICE_SOFFICE="$(command -v soffice || command -v libreoffice || true)"\n'
        )
        script = (
            f"set -eu\ncd {folder}\nunset AGENTOPS_OFFICE_HOME OFFICE_SOFFICE\n"
            'export HOME="$PWD" TMPDIR="$PWD" LANG=C.UTF-8 SAL_MAX_THREADS=2 '
            'OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MALLOC_ARENA_MAX=2\n'
            + layout + "exec python -I -B worker.py"
        )
        await command(["sh", "-c", script], timeout=60)
        meta = json.loads(await read("result.json", 12 << 20))
        if meta.get("error") or spec.get("ocr"):
            return meta
        if "render" in spec:
            return await read("page.png", 12 << 20)
        return (
            await read("output", 20 << 20), meta,
            None if spec["fmt"] == "pdf" else await read("preview", 32 << 20),
        )
    finally:
        # Only the random per-operation directory above is ever removed.
        await command(["rm", "-rf", "--", folder])
