#!/bin/bash
# Usage: rds2ntp.sh [freq_MHz] [rds2ntp.py options]
#   rds2ntp.sh 99.8 --dry-run
#   rds2ntp.sh 99.8 --delay 0.58 --debug
# Exits with status 3 if the radio freezes, so systemd can restart it.
dir=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
freq=99.8
if [[ $1 =~ ^[0-9]+(\.[0-9]+)?$ ]]; then freq=$1; shift; fi

# Prefer the project build (v1.3.1) over the system one
redsea="$dir/bin/redsea"; [ -x "$redsea" ] || redsea=redsea

# With --debug, also show rtl_fm's own messages
exec 3>/dev/null
[[ " $* " == *" --debug"* ]] && exec 3>&2

# Not a plain pipeline: bash would wait forever for a frozen rtl_fm.
radio= decoder=
cleanup() {
    local pids="$radio $decoder"
    kill $pids 2>/dev/null
    for _ in {1..30}; do
        kill -0 $radio 2>/dev/null || kill -0 $decoder 2>/dev/null || return
        sleep 0.1
    done
    kill -9 $pids 2>/dev/null   # frozen, ignores SIGTERM
}
trap cleanup EXIT

exec 4< <(exec rtl_fm -M fm -l 0 -A std -p 0 -s 171k -g 40 -F 9 -f "${freq}M" 2>&3)
radio=$!
exec 5< <(exec "$redsea" -r 171k -E -R <&4)
decoder=$!
exec 4<&-

"$dir/bin/python" "$dir/rds2ntp.py" "$@" <&5
status=$?
[ $status -eq 0 ] && echo "Radio stream ended (dongle missing or in use? try --debug)" >&2
exit $status
