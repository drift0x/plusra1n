# Research helpers (read-only analysis, session 4)

Small scripts used to trace the n66 charging gap. They only read files. Run from the repo root.

- `kc_adrp_xref.py <kernel.raw> <va>...` code that builds an address with ADRP+ADD (string/function refs).
  Caveat: register tracking is naive (stale ADRP values are not invalidated), so treat hits as candidates.
- `kc_branch_xref.py <kernel.raw> <va>...` direct B/BL callers.
- `kc_pointer_xref.py <kernel.raw> <va>...` raw 64-bit pointers (vtables, import tables).
- `dt_dump.py <devicetree.dtb> <out.json>` decode an Apple flattened devicetree to JSON.
