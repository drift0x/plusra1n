"""Research: build a stock-resources.json from a mounted stock iOS System image.

Read-only on the image. Lists every regular file under the given directories plus
the given single files, with size and SHA256, in the format stock_resources.py
reads (the same shape as the iPhone 7 D10 list). Symlinks and anything outside the
image root are refused.

usage: python3 tools/build_stock_resources.py MOUNT BUILD OUT.json --file P ... --dir D ...
"""
import argparse
import hashlib
import json
import os
from pathlib import Path


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('mount')
    ap.add_argument('build')
    ap.add_argument('out')
    ap.add_argument('--file', action='append', default=[])
    ap.add_argument('--dir', action='append', default=[])
    a = ap.parse_args()
    root = Path(a.mount).resolve()
    rows = []

    def add(relative):
        path = root / relative
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root):
            raise SystemExit(f'Not a regular file inside the image: {relative}')
        rows.append({'path': relative, 'sha256': sha256(path), 'size': path.stat().st_size})

    for relative in a.file:
        add(relative)
    for relative in a.dir:
        base = root / relative
        if not base.is_dir() or base.is_symlink():
            raise SystemExit(f'Not a directory inside the image: {relative}')
        for folder, dirs, files in os.walk(base):
            dirs.sort()
            for name in sorted(files):
                add(str((Path(folder) / name).relative_to(root)))
    data = {'schema': 1, 'build': a.build, 'files': rows,
            'capture_directories': a.dir, 'capture_files': a.file}
    Path(a.out).write_text(json.dumps(data, indent=1) + '\n')
    print(f'{len(rows)} files, {sum(r["size"] for r in rows)} bytes -> {a.out}')


if __name__ == '__main__':
    main()
