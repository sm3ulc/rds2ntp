#!/bin/bash
# Plot the RDS offset from chrony's refclocks log, including rotated logs.
# Usage: plot-rds.sh [24h|1week|1month|all] [logfile]     (default: all)
# Writes rds-24h.png, rds-1week.png and/or rds-1month.png to the current folder.
# Uses sudo only if the log isn't readable by you.
set -o pipefail
export LC_ALL=C TZ=UTC   # decimal points and UTC, whatever the system settings

range=${1:-all}
log=${2:-/var/log/chrony/refclocks.log}
case $range in
    24h|1week|1month) ranges=$range ;;
    all) ranges="24h 1week 1month" ;;
    *) echo "Usage: $0 [24h|1week|1month|all] [logfile]" >&2; exit 2 ;;
esac

tmp=$(mktemp -d) || exit 1
trap 'rm -rf "$tmp"' EXIT
# Rotated logs are refclocks.log.1, refclocks.log.2.gz, ...
read_logs='for f in "$1" "$1".[0-9]*; do [ -f "$f" ] && zcat -f "$f"; done; [ -f "$1" ]'
if [ -r "$log" ]; then sh -c "$read_logs" sh "$log"; else sudo sh -c "$read_logs" sh "$log"; fi \
    > "$tmp/log" || { echo "Can't read $log" >&2; exit 1; }

# Columns: date time refid DP L P raw_offset cooked_offset dispersion
# Filtered (one per poll) lines have "-" in the DP column.
awk '$3=="RDS"' "$tmp/log" | sort -k1,2 > "$tmp/rds"

plot() {  # name, start offset, x label format, tick seconds, sample size, filtered size, line width
    local out="rds-$1.png" start end
    start=$(date -d "$2" '+%Y-%m-%d %H:%M:%S'); end=$(date '+%Y-%m-%d %H:%M:%S')
    awk -v s="$start" '($1" "$2)>=s && $4!="-" {print $1, $2, $8*1000}' "$tmp/rds" > "$tmp/raw"
    # A blank line breaks the curve where polls are missing for over 20 minutes
    awk -v s="$start" '($1" "$2)>=s && $4=="-" {
        split($1,d,"-"); split($2,t,":")
        now=mktime(d[1]" "d[2]" "d[3]" "t[1]" "t[2]" "int(t[3]))
        if (last && now-last>1200) print ""
        last=now; print $1, $2, $8*1000}' "$tmp/rds" > "$tmp/filt"
    if [ ! -s "$tmp/raw" ]; then echo "$1: no RDS samples, skipped"; return 1; fi

    local plots="'$tmp/raw' using 1:3 with points pt 7 ps $5 lc rgb '#4a90c8' title 'samples'"
    [ -s "$tmp/filt" ] && plots="$plots, '$tmp/filt' using 1:3 with linespoints pt 7 ps $6 lw $7 lc rgb '#c0392b' title 'filtered (per poll)'"
    gnuplot <<G || return 1
set term png size 1400,600 font ',14'
set output '$out'
set xdata time
set timefmt '%Y-%m-%d %H:%M:%S'
set xrange ['$start':'$end']
set format x "$3"
set xtics $4
set xlabel 'UTC'
set ylabel 'offset (ms)'
set title 'RDS offset measured by chrony, last $1'
set key outside top right horizontal
set grid
set xzeroaxis lt 1 lc rgb '#555555'
plot $plots
G
    awk -v name="$1" '{s+=$3; q+=$3*$3; if(NR==1||$3<a)a=$3; if(NR==1||$3>b)b=$3}
        END{m=s/NR; v=q/NR-m*m; printf "%s: %d samples, mean %+.1f ms, std dev %.1f ms, min %+.1f, max %+.1f",name,NR,m,sqrt(v>0?v:0),a,b}' "$tmp/raw"
    echo " -> $out"
}

status=1
for r in $ranges; do
    case $r in
        24h)    plot 24h    '-24 hours' '%H:%M\n%d %b' 10800  1.2 1.6 3 ;;
        1week)  plot 1week  '-7 days'   '%a\n%d %b'    86400  0.6 0.9 2 ;;
        1month) plot 1month '-1 month'  '%d %b'        259200 0.3 0.5 1 ;;
    esac && status=0
done
exit $status
