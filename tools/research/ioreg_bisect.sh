#!/bin/zsh
# Find the IOService registry entry whose property read stalls the stock 15.8.8 kernel (the full `ioreg -l` hang,
# PORTING_NOTES 2026-11-30 session 6). Run after a plain `boot-stock-sshrd`. Read-only: one SSH call per entry,
# `ioreg -l -d1 -r -n <name>` (that entry only), the name logged on the Mac BEFORE the read. The first entry whose
# read kills SSH is the culprit. START (entry index) skips the early part of the tree that full dumps got past.
set -u
ROOT=${0:A:h:h:h}
PORT=${PORT:-2222}
STAMP=${STAMP:-$(date +%Y%m%d-%H%M)}
OUT=$ROOT/docs/diagnostics
LOG=$OUT/ioreg-bisect-stock-$STAMP.log
TREE=$OUT/ioreg-tree-noprops-stock-$STAMP.txt
OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=6
      -o ServerAliveInterval=1 -o ServerAliveCountMax=3 -p $PORT)
rsh() { SSHPASS=alpine $ROOT/Darwin/sshpass -e ssh $OPTS root@127.0.0.1 "export PATH=/usr/bin:/bin:/usr/sbin:/sbin; $*"; }
say() { print -r -- "[$(date +%H:%M:%S)] $*" | tee -a $LOG; }

pgrep -qf "iproxy $PORT 22" || { iproxy $PORT 22 >/dev/null 2>&1 & sleep 2; }
: > $LOG
say "uname: $(rsh 'uname -a')" || exit 1
say "names-only tree walk (no properties)..."
rsh 'ioreg -w0' | sed $'s/\x1b\\[[0-9;]*m//g' > $TREE
say "tree: $(grep -c -- '+-o ' $TREE) entries, $(wc -c < $TREE) bytes"
rsh 'echo STILL_UP' | grep -q STILL_UP || { say "phone died during the names-only walk"; exit 2; }

# entries in walk order: index<TAB>name<TAB>class<TAB>id
grep -- '+-o ' $TREE | sed -E 's/^[ |]*\+-o (.*)  <class ([^,]+), id (0x[0-9a-f]+).*/\1	\2	\3/' | nl -ba -w1 -s$'\t' > $TREE.idx
TOTAL=$(wc -l < $TREE.idx | tr -d ' ')
HUB=$(awk -F'\t' '$2=="IOReportHub"{print $1; exit}' $TREE.idx)
START=${START:-$(( ${HUB:-1} > 120 ? HUB - 120 : 1 ))}
say "IOReportHub at entry ${HUB:-?}; probing entries $START..$TOTAL"

while IFS=$'\t' read -r idx name class id; do
  (( idx < START )) && continue
  print -r -- "[$(date +%H:%M:%S)] probe $idx/$TOTAL $name <$class $id>" >> $LOG
  out=$(rsh "ioreg -l -w0 -d1 -r -n '$name' >/dev/null 2>&1; echo OK" 2>&1)
  if [[ $out != *OK* ]]; then
    say "STALL: entry $idx '$name' class $class id $id  (ssh: $out)"
    sleep 3; say "usb after: $(ioreg -p IOUSB -w0 | grep -ciE 'apple mobile|iphone')"
    exit 3
  fi
done < $TREE.idx
say "all entries $START..$TOTAL read without a stall"
