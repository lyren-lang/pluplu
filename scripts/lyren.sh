#!/bin/bash
# Build the stock Lyren toolchain. LYREN_OFFLINE=1 uses the current checkout.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
clone=$root/.vendor/lyren
url=https://github.com/ubugeeei-prod/lyren
log=$root/.vendor/lyren-boot.log
mkdir -p "$root/.vendor"

exec 9>"$root/.vendor/lyren.lock"
flock 9

if [[ ! -d $clone/.git ]]; then
    git clone --quiet "$url" "$clone" >&2
fi
cd "$clone"
if [[ -n $(git status --porcelain) ]]; then
    echo "lyren.sh: $clone has local changes. A clean stock checkout is required." >&2
    exit 3
fi
if [[ ${LYREN_OFFLINE:-0} != 1 ]]; then
    git pull --ff-only --quiet >&2 || echo "lyren.sh: pull failed, using $(git rev-parse --short HEAD)" >&2
fi

if ! ./x boot >"$log" 2>&1; then
    echo "lyren.sh: ./x boot failed for $(git rev-parse --short HEAD), see $log" >&2
    tail -n 20 "$log" >&2
    exit 2
fi

path=$(cat .work/boot-path)
printf '%s\n' "$path" > "$root/.vendor/lyr-path.new"
mv -f "$root/.vendor/lyr-path.new" "$root/.vendor/lyr-path"
printf '%s\n' "$path"
