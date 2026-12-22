#!/bin/sh
# Offline preflight. Read system metadata only. No repository refresh or installation.
set -eu
failed=0
fail() {
    printf '未满足  %s\n' "$1" >&2
    failed=1
}
os_id=$(awk -F= '$1=="ID"{gsub(/["\047]/,"",$2); print tolower($2)}' /etc/os-release)
kernel=$(uname -r)
arch=$(uname -m)
printf '系统 %s  内核 %s  架构 %s\n' "$os_id" "$kernel" "$arch"
[ "$os_id" = openeuler ] || fail '目标系统为 openEuler'
case "$kernel" in
    6.6|6.6.*|6.6-*) ;;
    *) fail '要求 Linux 6.6 系列' ;;
esac
[ "$arch" = x86_64 ] || fail '当前基线离线 wheel 面向 x86_64，其他架构需单独准备并验证'
if command -v rpm >/dev/null && command -v dnf >/dev/null; then
    rpm -q glibc || fail '请核对 glibc 安装记录'
    rpm -qf "$(command -v rpm)" "$(command -v dnf)" || fail '请核对 rpm 和 dnf 的 RPM 归属'
else
    fail '需要 rpm 和 dnf'
fi
if command -v python3.12 >/dev/null; then
    python3.12 -I -B - <<'PY' || fail '请核对 CPython、venv、ensurepip、glibc 及 SQLite 功能'
import sys, sqlite3, os, venv, ensurepip, ssl
if sys.implementation.name != "cpython" or sys.version_info[:2] != (3,12) or sys.maxsize <= 2**32:
    raise SystemExit("requires 64-bit CPython 3.12")
print("ensurepip", ensurepip.version())
libc = os.confstr("CS_GNU_LIBC_VERSION")
if tuple(map(int,libc.split()[-1].split(".")[:2])) < (2,34):
    raise SystemExit("requires glibc >= 2.34")
db=sqlite3.connect(":memory:")
if db.execute("""SELECT json_extract(json_set('{}','$.n',1),'$.n'),
                        count(*) FILTER (WHERE 1)""").fetchone() != (1,1):
    raise SystemExit("SQLite JSON and FILTER required")
db.executescript("""
    CREATE TABLE calls(tenant TEXT,task TEXT,at REAL,state TEXT);
    CREATE INDEX pending ON calls(at) WHERE state='pending';
    INSERT INTO calls VALUES('demo','job',1,'ok');
""")
if db.execute("""WITH top AS (SELECT task FROM calls GROUP BY task LIMIT 1)
                 SELECT group_concat(DISTINCT g.state) FROM top
                 JOIN calls g ON g.task=top.task GROUP BY top.task""").fetchone() != ("ok",):
    raise SystemExit("SQLite aggregation unavailable")
db.close()
print(libc,"SQLite",sqlite3.sqlite_version,"Python",sys.version.split()[0])
PY
else
    fail '未找到 python3.12'
fi
[ "$failed" -eq 0 ] || exit 1
printf '%s\n' '基础条件通过。仍需核验离线依赖、模型网关与目标机负载。'
