"""Research: which iPad kexts can hold which phone-only drivers.

Read-only. A transplant (src/plusra1n/kernel_transplant.py) needs every
donor segment in PARTS to fit inside the same-named segment of the slot kext,
and the slot must have no dependents. This reports both, plus whether each
donor's own OSBundleLibraries exist in the target kernel.

usage: PYTHONPATH=src python3 tools/slot_fit.py TARGET.raw DONOR.raw [--json out.json]
"""
import argparse
import json
import sys

from plusra1n.kc import KC

PARTS = ['__TEXT', '__TEXT_EXEC', '__DATA', '__DATA_CONST']


def sizes(k, name):
    segs = {s['name']: s['size'] for s in k.ksegments(name)}
    return {p: segs.get(p, 0) for p in PARTS}, sorted(set(segs) - set(PARTS))


def dependents(k, name):
    return sorted(n for n, e in k.kexts.items() if name in e.get('OSBundleLibraries', {}))


def matching(entry):
    out = set()
    for p in (entry.get('IOKitPersonalities') or {}).values():
        for key in ('IONameMatch', 'IOPropertyMatch', 'IOProviderClass'):
            v = p.get(key)
            if isinstance(v, list):
                out.update(map(str, v))
            elif v and not isinstance(v, dict):
                out.add(f'{key}={v}' if key == 'IOProviderClass' else str(v))
    return sorted(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('target')
    ap.add_argument('donor')
    ap.add_argument('--json')
    a = ap.parse_args()
    t, d = KC(a.target), KC(a.donor)
    phone = sorted(set(d.kexts) - set(t.kexts))
    ipad = sorted(set(t.kexts) - set(d.kexts))
    report = {'slots': {}, 'donors': {}, 'fits': {}}
    for n in ipad:
        s, other = sizes(t, n)
        report['slots'][n] = dict(sizes=s, other_segments=other, dependents=dependents(t, n),
                                  matches=matching(t.kexts[n]))
    for n in phone:
        s, other = sizes(d, n)
        libs = d.kexts[n].get('OSBundleLibraries', {})
        report['donors'][n] = dict(sizes=s, other_segments=other,
                                   missing_libraries=sorted(x for x in libs if x not in t.kexts),
                                   matches=matching(d.kexts[n]))
        report['fits'][n] = sorted(
            slot for slot, info in report['slots'].items()
            if not info['dependents'] and sum(s.values())
            and all(s[p] <= info['sizes'][p] for p in PARTS))

    w = sys.stdout.write
    kb = lambda v: f'{v / 1024:7.1f}'
    w('SLOTS (iPad-only)            TEXT  T_EXEC    DATA  D_CONST  dependents\n')
    for n, i in report['slots'].items():
        z = i['sizes']
        w(f'  {n[-30:]:30}' + ''.join(kb(z[p]) for p in PARTS) + f'  {",".join(x.split(".")[-1] for x in i["dependents"]) or "-"}\n')
    w('\nDONORS (phone-only)          TEXT  T_EXEC    DATA  D_CONST  fits in\n')
    for n, i in report['donors'].items():
        z = i['sizes']
        fits = ', '.join(x.split('.')[-1] for x in report['fits'][n]) or 'NONE'
        w(f'  {n[-30:]:30}' + ''.join(kb(z[p]) for p in PARTS) + f'  {fits}\n')
        if i['missing_libraries']:
            w(f'      missing libraries in target: {", ".join(i["missing_libraries"])}\n')
        if i['other_segments']:
            w(f'      extra segments: {", ".join(i["other_segments"])}\n')
    if a.json:
        open(a.json, 'w').write(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
