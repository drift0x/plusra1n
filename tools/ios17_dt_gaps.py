#!/usr/bin/env python3
"""Which devicetree nodes get a driver under an A9 kernel but none under the iOS 17 kernel (IONameMatch on
compatible/name). Usage: ios17_dt_gaps.py A9_KERNEL.raw K17.raw PHONE_DT.raw OUT.json  (docs/research/ios17/PLATFORM_INIT.md)"""
import sys, json, collections
sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parents[1] / 'src'))
from plusra1n.kc import KC
from plusra1n.devicetree import parse
def strings(v):
    return [x.decode('latin1') for x in v.split(b'\0') if x] if isinstance(v,bytes) else []
def personalities(kc):
    out=[]
    for kext,info in kc.kexts.items():
        for pname,p in (info.get('IOKitPersonalities') or {}).items():
            m=p.get('IONameMatch')
            if m is None: continue
            names=[m] if isinstance(m,str) else list(m)
            out.append({'kext':kext,'class':p.get('IOClass'),'provider':p.get('IOProviderClass'),'names':names})
    return out
dt=parse(open(sys.argv[3],'rb').read())
res={}
for tag,path in (('a9',sys.argv[1]),('a10_17',sys.argv[2])):
    ps=personalities(KC(path)); idx=collections.defaultdict(list)
    for p in ps:
        for n in p['names']: idx[n].append(p)
    res[tag]=idx
rows=[]
for nd in dt:
    props=nd.get('properties') or nd.get('props')
    keys=strings(props.get('compatible',b''))+strings(props.get('name',b''))
    a9=sorted({(p['kext'].split('.')[-1],p['class']) for k in keys for p in res['a9'].get(k,[])})
    a17=sorted({(p['kext'].split('.')[-1],p['class']) for k in keys for p in res['a10_17'].get(k,[])})
    if a9 and not a17:
        rows.append((nd['path'], keys[:3], a9))
print('nodes matched on A9 but by nothing in iOS 17:', len(rows))
for path,keys,a9 in rows: print(f"  {path:55} {','.join(keys)[:40]:40} <- {a9[0][1]} ({a9[0][0]})")
json.dump([{'node':p,'compatible':k,'a9_drivers':[list(x) for x in a]} for p,k,a in rows],open(sys.argv[4],'w'),indent=1)
