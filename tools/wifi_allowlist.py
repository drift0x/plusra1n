"""Research: which Wi-Fi firmware files the iOS 16 AppleBCMWLAN dext already accepts.

Read-only. The dext carries allowlists of firmware SHA-1s (32-byte slots: a 20-byte
SHA-1 then 12 zero bytes; the main list has ~10k slots). Firmware whose SHA-1 isn't
listed is refused. The iPhone 7 port wrote its four kristoff hashes over unused
slots. This reports, per firmware folder, which files are already allowed, so a
binary patch is only needed for the rest.

usage: python3 tools/wifi_allowlist.py DEXT_BINARY FIRMWARE_DIR [FIRMWARE_DIR...]
"""
import hashlib
import os
import sys


def main():
    blob = open(sys.argv[1], 'rb').read()
    missing_total = 0
    for folder in sys.argv[2:]:
        names = sorted(n for n in os.listdir(folder) if os.path.isfile(os.path.join(folder, n)))
        missing = []
        for name in names:
            digest = hashlib.sha1(open(os.path.join(folder, name), 'rb').read()).digest()
            at = blob.find(digest)
            # Only count a hit that sits in a slot: the 12 bytes after the SHA-1 are zero.
            if at < 0 or blob[at + 20:at + 32] != bytes(12):
                missing.append(name)
        print(f'{os.path.basename(folder.rstrip("/"))}: {len(names) - len(missing)} of {len(names)} allowed'
              + (f'; NOT allowed: {", ".join(missing)}' if missing else ''))
        missing_total += len(missing)
    sys.exit(1 if missing_total else 0)


if __name__ == '__main__':
    main()
