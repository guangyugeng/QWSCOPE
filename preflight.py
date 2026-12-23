"""Resolve only explicitly configured names via the enterprise DNS."""

import sys, os
from offline import enforce, endpoint, check_sources
from adapters import profiles
from integrations import agentloop_client

enforce()
p = profiles(sys.argv[1])
if not p:
    sys.exit("租户尚未登记任何服务")
if os.getenv("OFFICE_ISOLATION") == "opensandbox" and not any(k == "sandbox" or k.startswith("sandbox_") for k in p):
    sys.exit("已要求远程办公，缺少 sandbox 配置")
failed = False
for key, v in p.items():
    try:
        if v.get("tokenEnv") and not os.getenv(v["tokenEnv"]):
            raise KeyError("missing token")
        if v.get("ca") and not os.path.isfile(v["ca"]):
            raise FileNotFoundError()
        if key == "sandbox" or key.startswith("sandbox_"):
            from sandbox_runtime import settings
            settings(v)
            if "officeImage" in v or os.getenv("OFFICE_ISOLATION") == "opensandbox":
                from office_workspace import validate
                validate(v)
            if not any(v.get(x) for x in ("PyPI", "npm", "Maven", "OCI")) and v.get("officeImage"):
                print("远程办公工作区配置预检通过，尚未发起业务请求")
                continue
            for name in ("PyPI", "npm", "Maven", "OCI"):
                if not v[name]:
                    raise ValueError(name)
                for src in v[name]:
                    check_sources(v, {name: src})
        else:
            endpoint(v["url"])
        if key == "gateway" and not v["models"]:
            raise ValueError()
        if key == "RSI":
            if not v.get("workspace") or not v.get("task"):
                raise ValueError()
            agentloop_client(v)
        print(key, "地址和配置预检通过，尚未发起业务请求")
    except Exception as e:
        print(key, "未就绪", type(e).__name__)
        failed = True
sys.exit(int(failed))
