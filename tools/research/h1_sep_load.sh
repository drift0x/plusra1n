#!/bin/zsh
# H1 (docs/sep-research.md): plain stock SSHRD booted WITHOUT rsepfirmware, then the userland SEP load only.
# RAM-only: Preboot + xART mounted READ-ONLY, dmesg helper in a RAM tmpfs. No full `ioreg -l` (it hangs the stock
# kernel; see PORTING_NOTES 2026-11-30 session 6). Kernel log streamed to the Mac 4x/s during the load.
set -u
ROOT=${0:A:h:h:h}
PORT=${PORT:-2222}
STAMP=${STAMP:-$(date +%Y%m%d-%H%M)}
OUT=$ROOT/docs/diagnostics
NAME=${NAME:-h1-sep-load-stock-nors}
LOG=$OUT/$NAME-$STAMP.log
# SEPMODE: seputil firmware command (--load, --restore, ...). PUSH: local image copied to /mnt9/sep.img4 and used
# instead of the Preboot one (e.g. the H3 rsep.img4).
SEPMODE=${SEPMODE:---load}
PUSH=${PUSH:-}
STREAM=$OUT/.h1-stream-$STAMP.raw
DMESG=${DMESG:-$(ls $ROOT/work/targets/n66ap-20B82/build/*/plusra1n-dmesg 2>/dev/null | head -1)}
H=$(python3 -I -c "import json;print(json.load(open('$ROOT/work/targets/n66ap-20B82/state.json'))['stages']['capture']['preboot_hash'])")
OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=6
      -o ServerAliveInterval=1 -o ServerAliveCountMax=3 -p $PORT)
rsh() { SSHPASS=alpine $ROOT/Darwin/sshpass -e ssh $OPTS root@127.0.0.1 "export PATH=/usr/bin:/bin:/usr/sbin:/sbin; $*"; }
say() { print -r -- "[$(date +%H:%M:%S)] $*" | tee -a $LOG; }

pgrep -qf "iproxy $PORT 22" || { iproxy $PORT 22 >/dev/null 2>&1 & sleep 2; }
: > $LOG
say "uname: $(rsh 'uname -a')" || exit 1
say "rsepfirmware on nub: $(rsh "ioreg -p IODeviceTree -n iop-sep-nub -l -w0 | grep rsepfirmware" | sed $'s/\x1b\\[[0-9;]*m//g')"
say "sep-booted before: $(rsh "ioreg -r -l -w0 -c AppleSEPManager | grep sep-booted" | sed $'s/\x1b\\[[0-9;]*m//g')"

rsh 'mount | grep -q " /mnt9 " || mount_tmpfs /mnt9' 2>&1 | tee -a $LOG
rsh 'cat > /mnt9/plusra1n-dmesg && chmod 755 /mnt9/plusra1n-dmesg' < $DMESG
say "kernel log since boot (SEP lines):"; rsh '/mnt9/plusra1n-dmesg' 2>&1 | grep -i -E 'sep|tz0' | tee -a $LOG
IMG=/mnt6/$H/usr/standalone/firmware/sep-firmware.img4
if [[ -n $PUSH ]]; then rsh 'cat > /mnt9/sep.img4' < $PUSH; IMG=/mnt9/sep.img4; say "pushed $PUSH ($(rsh 'ls -la /mnt9/sep.img4'))"; fi

# XART=rw mounts the xART volume read-write (writes the SEP's anti-replay file, like a normal iOS boot). Default ro.
XART=${XART:-ro}
# DEV: volume device prefix (stock 15.8.8 kernel: disk0s1s, 16.1 kernel: disk1s)
DEV=${DEV:-disk0s1s}
[[ $XART == rw || $XART == ro ]] || { echo "XART must be ro or rw"; exit 1; }
if [[ $XART == rw ]]; then XOPT=""; else XOPT="-o ro"; fi
say "xART mount: $XART"
names=$(rsh "mkdir -p /mnt6 /mnt7; for s in 3 6; do echo \$(/System/Library/Filesystems/apfs.fs/apfs.util -p /dev/${DEV}\$s); done" | tr '\n' ' ')
say "volumes ${DEV}3/${DEV}6: $names"
[[ $names == "xART Preboot " ]] || { say "unexpected volume names, not mounting"; exit 2; }
rsh "mount_apfs -o ro /dev/${DEV}6 /mnt6; mount_apfs $XOPT /dev/${DEV}3 /mnt7; mount | grep -E '/mnt[67]'" 2>&1 | tee -a $LOG
rsh "ls -la /mnt6/$H/usr/standalone/firmware/sep-firmware.img4" 2>&1 | tee -a $LOG

# Live kernel log stream (separate SSH session).
(rsh 'while true; do /mnt9/plusra1n-dmesg | tail -80; echo "-----"; sleep 0.25; done' > $STREAM 2>&1 &)
sleep 3
say "gigalocker-init:"; rsh '/usr/libexec/seputil --gigalocker-init 2>&1 | head -4' 2>&1 | tee -a $LOG
say "seputil $SEPMODE $IMG (start)"
rsh "/usr/libexec/seputil $SEPMODE $IMG 2>&1 | head -8; echo LOAD_RETURNED" 2>&1 | tee -a $LOG

# Watch for 120 s: is SSH still answering, is the SEP up?
for i in {1..24}; do
  sleep 5
  r=$(rsh 'echo UP; ioreg -r -l -w0 -c AppleSEPManager | grep sep-booted; /usr/libexec/seputil --ping 2>&1 | head -1' 2>&1 | sed $'s/\x1b\\[[0-9;]*m//g' | tr '\n' ' ')
  usb=$(ioreg -p IOUSB -w0 | grep -ciE 'apple mobile|iphone')
  say "+$((i*5))s usb=$usb $r"
  [[ $r == *UP* ]] || { say "SSH gone"; break; }
done
pkill -f "plusra1n-dmesg | tail" 2>/dev/null
say "--- kernel log (deduplicated stream, SEP-related tail):"
awk '!seen[$0]++' $STREAM | grep -v '^-----' | sed $'s/\x1b\\[[0-9;]*m//g' > $STREAM.dedup
cat $STREAM.dedup >> $LOG; rm -f $STREAM $STREAM.dedup
grep -n -i -E 'sep|tz0|gigalocker|xart|panic' $LOG | tail -40
