#!/usr/bin/env python3
"""Attended iOS 17 charging run monitor (REHOST.md P5 60-minute limits). Read-only on the phone.

Every 30 s: kern.boottime + AppleARMPMUCharger keys + IOAccessoryUSBCurrentLimit (ioreg -l, serialize only).
Gauge (/mnt1/plusra1n-battery) every 120 s, every 60 s once V >= 4250 mV or T >= 3061 (0.1 K).
Exits at once with a line starting 'STOP:' on any limit, 'DONE: terminated' on normal end of charge, 'DONE: time' at 60 min."""
import re, subprocess, sys, time

SSH = sys.argv[2] if len(sys.argv) > 2 else 'ssh17.sh'   # wrapper: ssh to the phone (iproxy 2299)
LOG = sys.argv[1]
START = time.time()
log = open(LOG, 'a', buffering=1)


def out(line):
    stamp = time.strftime('%H:%M:%S') + f' +{(time.time() - START) / 60:5.1f}m '
    log.write(stamp + line + '\n'); print(stamp + line, flush=True)


def stop(reason):
    out('STOP: ' + reason + ' -> UNPLUG THE PHONE NOW'); sys.exit(2)


def ssh(cmd, timeout=40):
    try:
        r = subprocess.run([SSH, cmd], capture_output=True, text=True, timeout=timeout)
        return re.sub(r'\x1b\[[0-9;]*m', '', r.stdout + r.stderr)
    except subprocess.TimeoutExpired:
        return ''


def gauge():
    text = ssh('/mnt1/plusra1n-battery')
    vals = dict(re.findall(r'([\w.]+)=(\d+)', text))
    try:
        t, v, i, soc, fl = (int(vals[k]) for k in ('temp_0.1K', 'volt_mV', 'avgcur_mA', 'soc_pct', 'flags'))
    except KeyError:
        return None, text.strip()
    if i > 32767:
        i -= 65536
    if not (2731 <= t <= 3331 and 3000 <= v <= 4400 and 0 <= soc <= 100 and abs(i) < 4000):
        return None, text.strip()
    return {'T': t, 'V': v, 'I': i, 'SOC': soc, 'FC': bool(fl & 0x200), 'DSG': bool(fl & 1), 'flags': fl}, ''


def charger():
    text = ssh("/usr/sbin/sysctl -n kern.boottime; /usr/sbin/ioreg -rc AppleARMPMUCharger -l -w0 | /usr/bin/grep -E "
               "'\"(IsCharging|FullyCharged|ExternalConnected|ChargerConfiguration)\" =|\"AdapterDetails\" ='; "
               "/usr/sbin/ioreg -l -w0 | /usr/bin/grep -E '\"IOAccessoryUSBCurrentLimit\" ='")
    boot = re.search(r'sec = (\d+)', text)
    get = lambda k: (re.search(r'"%s" = (\w+)' % k, text) or [None, None])[1]
    cur = re.search(r'"Current"=(\d+)', text); pmu = re.search(r'"PMUConfiguration"=(\d+)', text)
    lim = re.findall(r'"IOAccessoryUSBCurrentLimit" = (\d+)', text)
    return {'boot': boot and boot[1], 'IsCharging': get('IsCharging'), 'FullyCharged': get('FullyCharged'),
            'Ext': get('ExternalConnected'), 'CC': get('ChargerConfiguration'),
            'Cur': cur and int(cur[1]), 'PMU': pmu and int(pmu[1]), 'Lim': max(map(int, lim)) if lim else None}


boot0 = None; base = None; prev = None; bad = 0; fc_since = None; taper_since = None; fully_hot = 0
next_gauge = 0.0
while True:
    now = time.time()
    if now - START >= 60 * 60:
        out('DONE: time (60 min)'); sys.exit(0)
    c = charger()
    if not c['boot']:
        bad += 1
        out(f'charger read failed ({bad})')
        if bad >= 2:
            stop('SSH/telemetry lost')
    else:
        if boot0 is None:
            boot0 = c['boot']
        if c['boot'] != boot0:
            stop(f'boottime changed (reset) {boot0} -> {c["boot"]}')
        if (c['PMU'] or 0) > 2000 or (c['Cur'] or 0) > 2100 or (c['Lim'] or 0) > 2100:
            stop(f'input above stock limits: {c}')
        if c['IsCharging'] == 'Yes' and (c['Cur'] == 0):
            stop(f'IsCharging Yes with adapter current 0: {c}')
    g_line = ''
    if now >= next_gauge:
        g, raw = gauge()
        if g is None:
            bad += 1
            out(f'gauge read failed/implausible ({bad}): {raw!r}')
            if bad >= 2:
                stop('gauge telemetry lost')
        else:
            bad = 0
            if base is None:
                base = dict(g, t=now)
            mins = (now - START) / 60
            if g['V'] >= 4300:
                stop(f'voltage {g["V"]} mV >= 4300 (IC charge voltage above 4.30 V)')
            if g['T'] >= 3131:
                stop(f'temperature {g["T"] / 10 - 273.15:.1f} C >= 40')
            if prev and g['T'] - prev['T'] >= 20:
                stop(f'temperature rose {(g["T"] - prev["T"]) / 10:.1f} K between reads')
            if g['T'] - base['T'] >= 50:
                stop(f'temperature {(g["T"] - base["T"]) / 10:.1f} K above baseline')
            if g['I'] > 1500 or (base['SOC'] >= 85 and g['I'] > 1000) or (now - base['t'] > 300 and g['I'] > base['I'] + 300):
                stop(f'current {g["I"]} mA too high (baseline {base["I"]} mA, SOC {base["SOC"]} %)')
            if g['V'] >= 4270 and g['I'] > 300:
                taper_since = taper_since or now
                if now - taper_since > 900:
                    stop('current not tapering (>300 mA for 15 min at >= 4270 mV)')
            else:
                taper_since = None
            if (g['FC'] or g['SOC'] >= 100) and g['I'] > 100:
                fc_since = fc_since or now
                if now - fc_since > 900:
                    stop('no termination 15 min after full')
            else:
                fc_since = None
            fully_hot = fully_hot + 1 if (c.get('FullyCharged') == 'Yes' and g['I'] > 100) else 0
            if fully_hot >= 2:
                stop('FullyCharged Yes while current > 100 mA on 2 reads')
            prev = g
            fast = g['V'] >= 4250 or g['T'] >= 3061
            next_gauge = now + (60 if fast else 120)
            g_line = (f'T={g["T"] / 10 - 273.15:.1f}C V={g["V"]} I={g["I"]:+d} SOC={g["SOC"]}% FC={int(g["FC"])} '
                      f'DSG={int(g["DSG"])} ')
            if g['FC'] and g['I'] <= 50 and c['IsCharging'] == 'No':
                out(g_line + f'| {c}'); out('DONE: terminated (FC set, current <= 50 mA, IsCharging No)'); sys.exit(0)
    out(g_line + f'| chg={c["IsCharging"]} full={c["FullyCharged"]} ext={c["Ext"]} cur={c["Cur"]} pmu={c["PMU"]} '
                 f'lim={c["Lim"]} cfg={c["CC"]}')
    time.sleep(max(1, 30 - (time.time() - now)))
