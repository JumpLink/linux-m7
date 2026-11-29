#!/bin/sh
DIR=$(cd "$(dirname "$0")" && pwd)
# usage: stage.sh <stage> <lines> <phys> — load msm with the m7_blt* parameters; report whether the phone survives.
st=$1
for i in $(seq 1 60); do [ -e /dev/ttyACM0 ] && lsusb | grep -q 0525 && break; sleep 3; done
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
lsusb | grep -q 0525 && echo "STAGE $st: phone alive" || echo "STAGE $st: phone gone"
