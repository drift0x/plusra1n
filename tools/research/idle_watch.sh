#!/bin/zsh
# Idle control: after a plain `boot-stock-sshrd`, do nothing but a light `uptime` over SSH every 5 s (no ioreg, no SEP,
# no mounts) and log when (if ever) the phone stops answering. Kernel uptime comes from the phone itself.
set -u
ROOT=${0:A:h:h:h}; PORT=${PORT:-2222}; MINUTES=${MINUTES:-10}
LOG=$ROOT/docs/diagnostics/idle-watch-${NAME:-stock}-${STAMP:-$(date +%Y%m%d-%H%M)}.log
OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=6 -p $PORT)
rsh() { SSHPASS=alpine $ROOT/Darwin/sshpass -e ssh $OPTS root@127.0.0.1 "export PATH=/usr/bin:/bin:/usr/sbin:/sbin; $*"; }
pkill -f "iproxy $PORT 22"; sleep 1; iproxy $PORT 22 >/dev/null 2>&1 & sleep 2
: > $LOG
end=$(( $(date +%s) + MINUTES * 60 ))
while (( $(date +%s) < end )); do
  r=$(rsh 'echo ALIVE; uptime 2>/dev/null || sysctl kern.boottime' 2>&1 | tr '\n' ' ')
  if [[ $r == ALIVE* ]]; then print -r -- "$(date +%H:%M:%S) ${r#ALIVE }" >> $LOG
  else print -r -- "$(date +%H:%M:%S) NO ANSWER: $r usb=$(ioreg -p IOUSB -w0 | grep -ciE 'apple mobile|iphone')" | tee -a $LOG; break; fi
  sleep 5
done
tail -3 $LOG
