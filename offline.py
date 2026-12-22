"""Runtime intranet validation, additionally enforce network boundaries on the host."""

import socket, ipaddress, re
from urllib.parse import urlsplit

ranges = [
    ipaddress.ip_network(x)
    for x in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "127.0.0.0/8",
        "fc00::/7",
        "::1/128",
    )
]


def check_host(host):
    addresses = {
        ipaddress.ip_address(info[4][0])
        for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    }
    if not addresses or any(not any(a in net for net in ranges) for a in addresses):
        raise PermissionError("internal network required")


def endpoint(url):
    p = urlsplit(url)
    if (
        p.scheme != "https"
        or not p.hostname
        or p.username is not None
        or p.fragment
        or p.query
        or "\\" in url
    ):
        raise ValueError("intranet HTTPS URL required")
    check_host(p.hostname)
    return p.hostname


def check_sources(cfg, policy):
    for name in ["PyPI", "npm", "Maven", "OCI"]:
        src = policy.get(name)
        if not src:
            continue
        if src not in cfg.get(name, []):
            raise PermissionError(name)
        if name == "OCI":
            if not re.fullmatch(
                r"[a-zA-Z0-9.-]+(?::[0-9]+)?/[a-zA-Z0-9./_-]+@sha256:[0-9a-f]{64}", src
            ):
                raise ValueError("internal OCI digest required")
            src = "https://" + src.split("/")[0]
        endpoint(src)


def enforce():
    import sys, os

    for key in list(os.environ):
        if key.lower() in ("https_proxy", "http_proxy", "all_proxy", "ftp_proxy"):
            os.environ.pop(key, None)
    os.environ.update(
        OTEL_SDK_DISABLED="false", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1"
    )

    if getattr(enforce, "active", False):
        return
    enforce.active = True

    def audit(event, args):
        if event not in ("socket.connect", "socket.sendto"):
            return
        sock, addr = args[0], args[-1]
        if sock.family not in (socket.AF_INET, socket.AF_INET6):
            return
        check_host(addr[0])

    sys.addaudithook(audit)
