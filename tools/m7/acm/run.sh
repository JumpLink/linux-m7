#!/bin/sh
DIR=$(cd "$(dirname "$0")" && pwd)
# usage: m7-run.sh <name> <local-script> <wait-seconds> <grep-pattern> — upload a script, run it over ACM, print matching lines
name=$1; script=$2; wait=${3:-10}; pat=${4:-.}
cd "${WERKSTATT:-$HOME/Projekte/werkstatt}" || exit 1
for i in $(seq 1 20); do [ "$(./scripts/phone-lease who m7)" = free ] && break; sleep 3; done
log=/tmp/m7-live-$name.log; rm -f $log
./scripts/phone-lease run m7 $name -- sh -c "python3 $DIR/put.py $script /tmp/$name.sh | tail -1; stty -F /dev/ttyACM0 raw -echo 115200; (timeout $((wait+25)) cat /dev/ttyACM0 > $log 2>/dev/null &); sleep 1; printf '\nsh /tmp/$name.sh\n' > /dev/ttyACM0; sleep $wait"
tr -d '\0' < $log | grep -aE "$pat"
