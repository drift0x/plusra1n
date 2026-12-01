"""Swap one codeless kext (IOKit personalities only) for another phone's, in prelink XML.

Used by NT4: the iPad J72 multitouch personality kext is replaced by the N66 one
(AppleMultitouchSPIN66 has no executable; it only points the shared
AppleMultitouchSPI driver at the N66 panel). Only __PRELINK_INFO and the stage
marker change; every byte outside them must stay identical.
"""

import copy

from .core import require
from .kc import KC, plist
from .kernel_transplant import xml_replace_entry


def with_overrides(entry, overrides):
    """The donor kext entry with extra keys added to every IOKit personality. Only new keys: an override never changes
    a key the donor already defines. Values: int, bool or str (what the prelink XML writer supports)."""
    entry = copy.deepcopy(entry)
    for key, value in (overrides or {}).items():
        require(isinstance(key, str) and isinstance(value, (bool, int, str)), f'Unsupported personality override {key!r}.')
        personalities = entry.get('IOKitPersonalities', {})
        require(personalities, 'The donor kext has no IOKit personalities to extend.')
        for name, personality in personalities.items():
            require(key not in personality, f'Personality {name!r} already defines {key!r}; overrides only add keys.')
            personality[key] = value
    return entry


def apply(source, donor, work, old, new, marker, replacement, overrides=None):
    k, d = KC(source), KC(donor)
    require(old in k.kexts and new not in k.kexts and new in d.kexts, 'Unexpected personality kexts.')
    for kc, name in ((k, old), (d, new)):
        require(not kc.kexts[name].get('_PrelinkExecutableLoadAddr') and not kc.ksegments(name),
                f'{name} is not codeless.')
    require(not any(old in e.get('OSBundleLibraries', {}) for e in k.kexts.values()), f'A driver depends on {old}.')
    entry = with_overrides(d.kexts[new], overrides)
    missing = [lib for lib in entry.get('OSBundleLibraries', {}) if lib not in k.kexts]
    require(not missing, f'Missing libraries for {new}: {missing}')
    xml, inlined = xml_replace_entry(k, old, entry)
    original, parsed = plist(k.xml), plist(xml)
    expected = copy.deepcopy(original)
    expected['_PrelinkInfoDictionary'] = [entry if e['CFBundleIdentifier'] == old else e for e in expected['_PrelinkInfoDictionary']]
    require(parsed == expected, 'Unrelated metadata changed.')
    out = bytearray(k.data)
    info = next(s for s in k.segments if s['name'] == '__PRELINK_INFO')
    require(len(xml) <= info['size'], 'Prelink XML exceeds its allocation.')
    at = k.offset(info['addr'])
    out[at:at + info['size']] = xml.ljust(info['size'], b'\0')
    require(k.data.count(marker) == 1 and len(marker) == len(replacement), 'Stage marker differs.')
    ma = k.data.index(marker)
    out[ma:ma + len(marker)] = replacement
    restored = bytearray(out)
    for a, z in ((at, at + info['size']), (ma, ma + len(marker))):
        restored[a:z] = k.data[a:z]
    require(restored == k.data, 'Changed bytes outside prelink info and the marker.')
    (work / 'kernelcache.raw').write_bytes(out)
    v = KC(work / 'kernelcache.raw')
    require(v.segments == k.segments and len(v.kexts) == len(k.kexts) and old not in v.kexts and v.kexts[new] == entry,
            'Personality swap did not land as expected.')
    return bytes(out), {'replaced_bundle': old, 'donor_bundle': new, 'XML_bytes': len(xml), 'XML_capacity': info['size'],
                        'shared_XML_references_inlined': inlined,
                        'personalities': sorted(entry.get('IOKitPersonalities', {})),
                        'personality_overrides': dict(overrides or {})}
