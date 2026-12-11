#!/usr/bin/env python3
"""Derive a TSMC (N66mAP, S8003) target profile from its Samsung (N66AP, S8000) twin.

The two iPhone 6s Plus boards run the same firmware: same iPhone8,2 15.8.8 IPSW, same iPad 5 IPSW (J71t instead
of J71s), same kernel. The only profile differences are the board name/CPID, the J71 resource model, and three
board-named stock files on the phone (thermal plist, jetsam plist, CMCapture folder). The mapping is learned from
the existing, hardware-reviewed n66ap-20B82 -> n66map-20B82 pair, and `--check` proves it reproduces that pair byte
for byte before it is applied to another build.

    python3 tools/derive_tsmc_target.py --check
    python3 tools/derive_tsmc_target.py n66ap-20H392 n66map-20H392
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGETS = ROOT / 'profiles' / 'targets'

# Files the TSMC target never carries (all their patches are disabled; see n66map-20B82).
SKIP = {'devicetree-patches.json', 'ibec-patches.json',  # ibec: offsets are for the n66ap iBEC build
        'pcie-rehost.json',  # Samsung A9 PCIe (AppleS8000PCIe); the TSMC board needs AppleS8003PCIe, not derived yet
        'gpu-rehost.json',   # GPU stack, derived against the Samsung PCIe kernel (needs --pcie)
        'display-rehost.json',  # display PMU + panel, derived against the Samsung GPU kernel (needs --gpu)
        'display-graft.json',   # the H8 display-leaf graft, derived on the Samsung d1 stage output
        'touch-17.json'}        # the touch personality, pinned on the Samsung d5d storage kernel

# Stock files whose name AND bytes differ between the boards (from the phone's 15.8.8 IPSW, both boards).
STOCK = [
    ('System/Library/ThermalMonitor/N66AP-Info.plist', 'System/Library/ThermalMonitor/N66mAP-Info.plist',
     'c67dc4984c468bbc629e3e352323c40ede1bae9932175d95eb1206feeca8022f', 29871,
     'ad088ac21eb7d707008bd69a1d5da27c6254c814b9c066c318caf8c3a767b137', 27629),
    ('System/Library/LaunchDaemons/com.apple.jetsamproperties.N66.plist',
     'System/Library/LaunchDaemons/com.apple.jetsamproperties.N66m.plist',
     '21156e2b8120b6b0e6e8a03f7df61d78e70af3418e902b50d89c18546ee2b00e', 145506,
     'cd2cce5d90991ef17bd55e6aa8b5b25b65d533c8713fb2db8feeac624f28f8d2', 145506),
]

TEXT = [
    ('N66AP (Samsung S8000)', 'N66MAP (TSMC S8003)'),
    ('iPhone 6s Plus (Samsung S8000)', 'iPhone 6s Plus (TSMC S8003)'),
    ('"model": "n66ap"', '"model": "n66map"'),
    ('"model": "j71sap"', '"model": "j71tap"'),
    ('"resource_model": "j71sap"', '"resource_model": "j71tap"'),
    ('"cpid": "0x8000"', '"cpid": "0x8003"'),
    ('with board N66AP is accepted', 'with board N66mAP is accepted'),
    ('"kernel_from_target": "n66ap-', '"kernel_from_target": "n66map-'),
    ('CMCapture.framework/N66/', 'CMCapture.framework/N66m/'),
    ('CMCapture.framework/N66"', 'CMCapture.framework/N66m"'),
]


def limitation(build_dir: str) -> tuple[str, str]:
    return (f'Only iPhone8,2 with board N66AP is accepted by this target; the TSMC A9 variant uses n66map-{build_dir}.',
            f'Only iPhone8,2 with board N66mAP is accepted by this target; the Samsung A9 variant uses n66ap-{build_dir}.')


def convert(text: str, build: str) -> str:
    old, new = limitation(build)
    text = text.replace(old, new)
    for a, b in TEXT:
        text = text.replace(a, b)
    # 70-cpu-pin-plan.md: the CPU speed pin was traced on the Samsung S8000 kernel and DVFM table only; never carried over.
    text = re.sub(r'\s*ApplePMGRCPUFixedFreq=[^\s"]*', '', text)
    for old_path, new_path, old_sha, old_size, new_sha, new_size in STOCK:
        text = text.replace(old_path, new_path)
        # A size always directly follows its sha256 / source_sha256 in these profiles.
        text = re.sub(rf'"{old_sha}"(\s*,\s*"(?:source_)?size":\s*){old_size}\b', rf'"{new_sha}"\g<1>{new_size}', text)
        text = text.replace(old_sha, new_sha)
    return text


def derive(source: str, dest: str) -> dict[str, str]:
    build = source.split('-', 1)[1]
    out = {}
    for path in sorted((TARGETS / source).iterdir()):
        if path.suffix == '.json' and (path.name not in SKIP or '"applies_to_both_boards": true' in path.read_text()):
            out[path.name] = convert(path.read_text(), build)
    _, pointer = limitation(build)
    leftovers = [name for name, text in out.items()
                 if re.search(r'board N66AP\b|N66AP-Info|jetsamproperties\.N66\.plist|"n66ap"|j71sap|0x8000\b|Samsung|FixedFreq', text.replace(pointer, ''))]
    if leftovers:
        sys.exit(f'Samsung-only values remain after conversion in: {", ".join(leftovers)}')
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('source', nargs='?')
    parser.add_argument('dest', nargs='?')
    parser.add_argument('--check', action='store_true', help='prove the mapping reproduces n66map-20B82 exactly')
    args = parser.parse_args()
    if args.check:
        derived, reference = derive('n66ap-20B82', 'n66map-20B82'), TARGETS / 'n66map-20B82'
        names = sorted(p.name for p in reference.iterdir() if p.suffix == '.json')
        if sorted(derived) != names:
            sys.exit(f'file set differs: {sorted(derived)} vs {names}')
        bad = [n for n in names if derived[n] != (reference / n).read_text()]
        if bad:
            sys.exit(f'derived differs from the reviewed TSMC profile in: {", ".join(bad)}')
        print(f'OK: n66ap-20B82 -> n66map-20B82 reproduced byte for byte ({len(names)} files).')
        return
    if not (args.source and args.dest):
        parser.error('give SOURCE DEST, or --check')
    dest = TARGETS / args.dest
    if dest.exists():
        sys.exit(f'{dest} exists; remove it first.')
    dest.mkdir()
    for name, text in derive(args.source, args.dest).items():
        (dest / name).write_text(text)
    print(f'wrote {dest.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
