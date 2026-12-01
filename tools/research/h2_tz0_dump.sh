#!/bin/zsh
# H2 read-only capture (docs/sep-research.md section 4/5): run AFTER `boot-stock-sshrd` (no --with-sep) is up.
# Reads only: IODeviceTree plane, /chosen, memory-map, carveout-memory-map, /arm-io/sep, nvram, kernel log.
# The only write is a RAM tmpfs on /mnt9 for the dmesg helper (gone at reboot). No SEP load, no disk mounts.
set -u
ROOT=${0:A:h:h:h}
PORT=${PORT:-2222}
STAMP=${STAMP:-$(date +%Y%m%d-%H%M)}
OUT=$ROOT/docs/diagnostics
SSHPASS_BIN=$ROOT/Darwin/sshpass
[[ -x $SSHPASS_BIN ]] || SSHPASS_BIN=$(ls $ROOT/work/deps/*/Darwin/sshpass 2>/dev/null | head -1)
DMESG=${DMESG:-$(ls $ROOT/work/targets/n66ap-20B82/build/*/plusra1n-dmesg 2>/dev/null | head -1)}
OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=10 -p $PORT)
rsh() { SSHPASS=alpine $SSHPASS_BIN -e ssh $OPTS root@127.0.0.1 "export PATH=/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin; $*"; }

pgrep -qf "iproxy $PORT 22" || { iproxy $PORT 22 >/dev/null 2>&1 & sleep 2; }
rsh 'uname -a' || { echo "SSH not reachable on $PORT"; exit 1; }

rsh 'ioreg -p IODeviceTree -l -w0'            > $OUT/h2-ioreg-dt-stock-15.8.8-$STAMP.txt
rsh 'nvram -p'                                 > $OUT/h2-nvram-stock-15.8.8-$STAMP.txt 2>&1
if [[ -n $DMESG ]]; then
  rsh 'mount | grep -q " /mnt9 " || mount_tmpfs /mnt9'
  rsh 'cat > /mnt9/plusra1n-dmesg && chmod 755 /mnt9/plusra1n-dmesg' < $DMESG
  rsh '/mnt9/plusra1n-dmesg'                    > $OUT/h2-msgbuf-stock-15.8.8-$STAMP.txt 2>&1
fi
echo "--- nvram tz0:"; grep -i tz0 $OUT/h2-nvram-stock-15.8.8-$STAMP.txt
echo "--- DT lines (tz0/sep/memory-map/carveout):"
grep -n -i -E 'tz0|tz1|sepfw|sep-|"SEP|carveout|memory-map|region-id|TrustCache|RAMDisk|Kernel-|ap-manifest|rsepfirmware' \
  $OUT/h2-ioreg-dt-stock-15.8.8-$STAMP.txt | cut -c1-220
echo "--- kernel log (sep/tz):"; grep -i -E 'sep|tz0|trustzone|carveout' $OUT/h2-msgbuf-stock-15.8.8-$STAMP.txt 2>/dev/null | head -40
