# 28-gpudisp pre-DFU#1 (2026-12-07 ET)
Commits (local only): 165e7a1 storage-boot gate (gpu shims + display d5b), 7b8785d display-graft.json also_derived_on c65c04d5.
Diff: /workspace/f3-probe/28-gpudisp.diff (vs 4e22cb1).
First build refused: "Display graft: the stage output is not the kernel display-graft.json was derived on" (rootful changed d1 output).
Fix: derive_display_graft.py re-run on new d1 output c65c04d5 -> identical in every section; pinned it.
New kernel raw 45bcf581e96f = predicted (dry 785f4d8b + 8 rootful bytes, no overlap). im4p feef92bc.
Sync: 385 files identical Mac vs box. Mac tests: 637 run, only the 2 known errors.
cpus=1: RAM-only GPU/display boots used the same ibec-patches.json (IB17-2 cpus=1 wfi=0).
DT patches do not depend on GPU/display -> devicetree.img4 expected unchanged.
DFU#1 runner PID 10071 armed 14:20:09 ET (30 min).
