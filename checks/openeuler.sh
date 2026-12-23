#!/bin/sh
# Local preflight. No system package changes and no repository metadata refresh.
set -eu
cd "$(dirname "$0")/.."
umask 077
failed=0
issue() { printf '未通过　%s\n' "$1" >&2; failed=1; }

case "${1:-}" in
    "") mode=target ;;
    --wheels-only) mode=wheels ;;
    *) echo "用法: sh checks/openeuler.sh [--wheels-only]" >&2; exit 2 ;;
esac
[ "$#" -le 1 ] || exit 2
if [ "$mode" = target ]; then
    os_id=$(awk -F= '$1=="ID" {gsub(/["\047]/,"",$2); print tolower($2)}' /etc/os-release)
    kernel=$(uname -r)
    arch=$(uname -m)
    printf '系统 %s　内核 %s　架构 %s\n' "$os_id" "$kernel" "$arch"
    [ "$os_id" = openeuler ] || issue '目标系统为 openEuler'
    case "$kernel" in
        6.6|6.6.*|6.6-*) ;;
        *) issue '目标内核为 Linux 6.6 系列' ;;
    esac
    [ "$arch" = x86_64 ] || issue '本交付沿用 x86_64 基线，其他架构需单独准备及验证原生 wheel'
    if command -v rpm >/dev/null 2>&1; then
        rpm -q glibc || issue 'RPM 数据库未确认 glibc'
    else
        issue '缺少 rpm'
    fi
    if command -v dnf >/dev/null 2>&1; then
        dnf --cacheonly --version || issue '无法运行离线 DNF'
    else
        issue '缺少 dnf'
    fi
else
    echo '只检查本机解释器和离线依赖。跳过 openEuler、内核、架构及 RPM/DNF 验收。'
fi
if command -v python3.12 >/dev/null 2>&1; then
    python3.12 - <<'PY' || issue '需要 CPython 3.12、glibc 2.34+、venv、ensurepip 和 SQLite JSON'
import ensurepip, os, sqlite3, sys, venv
libc = os.confstr("CS_GNU_LIBC_VERSION")
print(libc, sys.implementation.name, sys.version.split()[0], "SQLite", sqlite3.sqlite_version)
if sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 12):
    raise SystemExit(1)
if tuple(map(int, libc.split()[1].split("."))) < (2, 34):
    raise SystemExit(1)
db = sqlite3.connect(":memory:")
if db.execute("select json_extract(?, '$.ok')", ('{"ok":1}',)).fetchone() != (1,):
    raise SystemExit(1)
db.execute("create table docs(body text)")
db.execute("insert into docs values ('正文')")
if db.execute("select substr(body,1,1) from docs where (rowid,body)<(2,'')").fetchone() != ("正",):
    raise SystemExit(1)
PY
else
    issue '缺少 python3.12'
fi
wheels=${AGENTOPS_WHEEL_DIR:-./wheels}
[ -d "$wheels" ] || issue '缺少本地 wheel 目录，请设置 AGENTOPS_WHEEL_DIR'
[ "$failed" -eq 0 ] || exit 1

tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
python3.12 -m venv "$tmp/check"
PIP_CONFIG_FILE=/dev/null "$tmp/check/bin/python" -m pip --isolated install \
    --no-cache-dir --dry-run --ignore-installed --disable-pip-version-check --no-index \
    --only-binary=:all: --find-links "$wheels" -r locked.txt
if [ "$mode" = target ]; then
    echo '目标环境预检与离线依赖解析通过。请继续安装并运行功能验收。'
else
    echo '本机离线依赖解析通过。未验收目标系统。'
fi
