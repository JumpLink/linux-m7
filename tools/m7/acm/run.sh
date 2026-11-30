#!/bin/sh
DIR=$(cd "$(dirname "$0")" && pwd)
# usage: run.sh <name> <local-script> <wait-seconds> <grep-pattern>
name=$1; script=$2; wait=${3:-10}; pat=${4:-.}
tty=${M7_TTY:-$(python3 "$DIR/find_tty.py" --timeout 60)} || exit 1
cd "${WERKSTATT:-$HOME/Projekte/werkstatt}" || exit 1
for i in $(seq 1 20); do [ "$(./scripts/phone-lease who m7)" = free ] && break; sleep 3; done
log=/tmp/m7-live-$name.log; rm -f "$log"
./scripts/phone-lease run m7 "$name" -- env M7_TTY="$tty" sh -c \
  "python3 '$DIR/put.py' '$script' '/tmp/$name.sh' | tail -1; python3 '$DIR/ser.py' --timeout '$wait' 'sh /tmp/$name.sh' > '$log' 2>&1" || exit $?
tr -d '\0' < "$log" | grep -aE "$pat"
