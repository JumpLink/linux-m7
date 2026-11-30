#!/bin/sh
DIR=$(cd "$(dirname "$0")" && pwd)
# usage: stage.sh <stage> — upload and load msm/panel from $M7_BUILD.
st=$1
tty=$(python3 "$DIR/find_tty.py" --timeout 180) || exit 1
export M7_TTY="$tty"
sleep 8
python3 "$DIR/put.py" "${M7_BUILD:?set M7_BUILD to the module build dir}"/msm-new.ko /tmp/msm.ko | tail -1
[ -e "${M7_BUILD:?set M7_BUILD to the module build dir}"/panel-new.ko ] && python3 "$DIR/put.py" "${M7_BUILD:?set M7_BUILD to the module build dir}"/panel-new.ko /tmp/panel.ko | tail -1
cat > /tmp/m7-stage-remote.sh <<EOF
echo m7-stage-$st > /dev/kmsg
cp /tmp/msm.ko /lib/modules/msm.ko
[ -e /tmp/panel.ko ] && cp /tmp/panel.ko /lib/modules/panel_htc_m7ul.ko
while read -r n; do
  echo m7-modules: insmod \$n > /dev/kmsg
  insmod /lib/modules/\$n.ko
done < /lib/modules/order
sleep 14
dmesg | grep -E 'M7_MDP4_|M7_PANEL_ENABLE_DONE|vblank time|flip_done|Oops|BUG' | tail -14
EOF
python3 "$DIR/put.py" /tmp/m7-stage-remote.sh /tmp/stage.sh | tail -1
python3 "$DIR/ser.py" --timeout 70 "sh /tmp/stage.sh" 2>&1 | tail -14
sleep 5
python3 "$DIR/find_tty.py" --timeout 5 >/dev/null && echo "STAGE $st: phone alive" || echo "STAGE $st: phone gone"
