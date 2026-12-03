"""Rebuild resources/kernel/panic_text17.flat from its C/assembly source and print its sha256.

Developer-only (needs Xcode's clang); run from the repo root:  PYTHONPATH=src python3 tools/build_panic_text.py
Then pin the printed sha256 as kernel_panic_text.BLOB_SHA256.
"""
import hashlib
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from plusra1n.core import Project  # noqa: E402
from plusra1n import kernel_panic_text as pt  # noqa: E402

with tempfile.TemporaryDirectory() as folder:
    flat, symbols, base = pt.compile_renderer(Project(ROOT, 'n66ap-21H461'), Path(folder))
pt.BLOB.write_bytes(flat)
print(f'{pt.BLOB.relative_to(ROOT)}: {len(flat)} bytes, sha256 {hashlib.sha256(flat).hexdigest()}')
