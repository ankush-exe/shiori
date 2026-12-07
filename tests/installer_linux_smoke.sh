#!/bin/sh
set -eu

repo_dir=${1:?repository directory required}
target=${2:?distribution name required}
case "$target" in
    ubuntu|debian|mint)
        export DEBIAN_FRONTEND=noninteractive
        apt-get update -qq
        apt-get install -y -qq ca-certificates curl python3 python3-venv python3-pip
        ;;
    fedora)
        dnf install -y ca-certificates curl python3 python3-pip
        ;;
    arch)
        pacman -Syu --noconfirm --needed ca-certificates curl python python-pip
        ;;
    alpine)
        apk add --no-cache ca-certificates curl python3 py3-pip py3-virtualenv
        ;;
    *) echo "unknown Linux smoke target: $target" >&2; exit 2 ;;
esac

python_bin=$(command -v python3 || command -v python)
"$python_bin" -c 'import sqlite3,sys; assert sys.version_info >= (3,11); c=sqlite3.connect(":memory:"); c.execute("CREATE VIRTUAL TABLE temp.fts USING fts5(value)"); c.close()'
command -v curl >/dev/null
command -v mktemp >/dev/null

export HOME=/tmp/shiori-smoke-home
mkdir -p "$HOME/.local/share/shiori" "$HOME/.local/bin"
printf 'preserve-me\n' > "$HOME/.local/share/shiori/sentinel"
export PATH="$HOME/.local/bin:$PATH"

sh "$repo_dir/install.sh"
shiori --version
shiori --version | grep -Eq '^shiori [0-9]+\.[0-9]+\.[0-9]+$'
shiori --help >/dev/null
test -x "$HOME/.local/bin/shiori"
test -f "$HOME/.local/opt/notch/.notch-managed"
test -L "$HOME/.local/opt/notch/current"
test "$(cat "$HOME/.local/share/shiori/sentinel")" = preserve-me

# A second installer invocation must treat the existing managed installation as
# an update/reinstall, preserve user data, and must not print the fresh-install ask.
previous_environment=$(readlink "$HOME/.local/opt/notch/current")
sh "$repo_dir/install.sh" > /tmp/shiori-second-install.log
if grep -q 'Enjoying SHIORI?' /tmp/shiori-second-install.log; then
    echo 'fresh-install star request appeared during an existing installation' >&2
    exit 1
fi
shiori --version
shiori --version | grep -Eq '^shiori [0-9]+\.[0-9]+\.[0-9]+$'
shiori --help >/dev/null
test "$(cat "$HOME/.local/share/shiori/sentinel")" = preserve-me
test -x "$HOME/.local/opt/notch/current/bin/shiori"
test -x "$previous_environment/bin/shiori"
test "$(stat -c '%a' "$HOME/.local/bin/shiori" 2>/dev/null || stat -f '%Lp' "$HOME/.local/bin/shiori")" = 755
