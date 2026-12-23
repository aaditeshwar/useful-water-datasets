#!/bin/sh
# Start a long job in the background (for the Claude Code agent on the NFS machine, reached through the bridge).
#
#   sh scripts/run_bg.sh NAME 'STEP [&& STEP ...]'
#
# Each STEP must be `.venv/bin/python <static|dynamic|derived>/<path>.py [args]` (or .venv-grrr/bin/python), or
# `.venv/bin/python -m pytest [args]`. Arguments may hold only letters, digits and _ . / , = : - ; no quotes, pipes,
# redirections, $, ; or a lone &. Anything else is refused, so this launcher starts this repository's own scripts
# and nothing else. Output goes to logs/_NAME.log (ending "EXIT <status>"); a line "NAME | PID | log | start" is
# added to logs/jobs.txt.
set -eu
cd "$(dirname "$0")/.."
[ $# -eq 2 ] || { echo "usage: sh scripts/run_bg.sh NAME 'STEP [&& STEP ...]'"; exit 2; }
name=$1
cmd=$2
case "$name" in "" | *[!A-Za-z0-9_-]*) echo "refused: NAME may hold only letters, digits, _ and -"; exit 2 ;; esac
if printf '%s' "$cmd" | grep -q "[;|\`\$<>(){}\\\\'\"]"; then
    echo "refused: the command holds a shell metacharacter"; exit 2
fi
printf '%s\n' "$cmd" | sed 's/&&/\n/g' | while IFS= read -r step; do
    step=$(printf '%s' "$step" | sed 's/^ *//; s/ *$//')
    printf '%s' "$step" | grep -Eq '^\.venv(-grrr)?/bin/python ((static|dynamic|derived)/[A-Za-z0-9_/]+\.py|-m pytest)( +[A-Za-z0-9_./,=:-]+)*$' \
        || { echo "refused step: $step"; exit 2; }
done || exit 2
log="logs/_$name.log"
[ -e "$log" ] && { echo "refused: $log exists already (pick another NAME)"; exit 2; }
mkdir -p logs
nohup sh -c "$cmd; echo EXIT \$?" > "$log" 2>&1 &
pid=$!
start=$(date '+%Y-%m-%d %H:%M:%S %Z')
echo "$name | $pid | $log | $start" >> logs/jobs.txt
echo "started $name: PID $pid, log $log, $start"
