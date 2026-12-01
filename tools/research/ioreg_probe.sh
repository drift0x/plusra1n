#!/bin/zsh
# Probe registry entries one at a time, names only (`ioreg -w0 -d1 -r -n NAME`: that entry's one-line listing,
# no properties, no children). The name is logged on the Mac before each probe; the first one that kills SSH is
# the trigger. A probe with no answer in WAIT s while the phone still answers is logged BLOCKED. Read-only. Usage: ioreg_probe.sh ENTRY_LIST_FILE
set -u
ROOT=${0:A:h:h:h}; PORT=${PORT:-2222}; LIST=$1
LOG=$ROOT/docs/diagnostics/ioreg-probe-${NAME:-stock}-${STAMP:-$(date +%Y%m%d-%H%M)}.log
OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=6
      -o ServerAliveInterval=1 -o ServerAliveCountMax=3 -p $PORT)
rsh() { SSHPASS=alpine $ROOT/Darwin/sshpass -e ssh -n $OPTS root@127.0.0.1 "export PATH=/usr/bin:/bin:/usr/sbin:/sbin; $*"; }
pgrep -qf "iproxy $PORT 22" || { iproxy $PORT 22 >/dev/null 2>&1 & sleep 2; }
: > $LOG
while read -r name; do
  [[ -z $name ]] && continue
  print -r -- "$(date +%H:%M:%S) probe $name" >> $LOG
  tmp=$(mktemp); rsh "ioreg -w0 -d1 -r -n '$name' 2>&1; echo PROBE_OK" > $tmp 2>&1 &
  pid=$!; for i in {1..${WAIT:-15}}; do kill -0 $pid 2>/dev/null || break; sleep 1; done
  if kill -0 $pid 2>/dev/null; then
    kill $pid 2>/dev/null
    if rsh 'echo ALIVE' 2>/dev/null | grep -q ALIVE; then
      print -r -- "$(date +%H:%M:%S) BLOCKED on '$name' (no answer in ${WAIT:-15} s; phone still alive)" | tee -a $LOG; rm -f $tmp; continue
    fi
    print -r -- "$(date +%H:%M:%S) STALL on '$name' (no answer, phone gone)" | tee -a $LOG; rm -f $tmp; exit 3
  fi
  out=$(sed $'s/\x1b\\[[0-9;]*m//g' $tmp); rm -f $tmp
  if [[ $out != *PROBE_OK* ]]; then
    print -r -- "$(date +%H:%M:%S) STALL on '$name' (ssh: ${out//$'\n'/ })" | tee -a $LOG; exit 3
  fi
  print -r -- "   ${${(f)out}[1]}" >> $LOG
done < $LIST
print -r -- "$(date +%H:%M:%S) all entries listed without a stall" | tee -a $LOG
