# iOS 17 test programs (sources)

Our own test programs for the RAM-only iOS 17 research boots, run by `./run.sh --target n66ap-20B82 ios17-test …`
(and the app's Research screen):

| Program | What it does | Run by |
| --- | --- | --- |
| `colourbars/` | IOMobileFramebuffer probe / fill / swap with test patterns (vbars, bands, splash, solid colour), IRQ counters, kdebug trace | `ios17-test display` |
| `metaltest/` | Metal on the A9 GPU: blits, compile-from-source + compute, textures, events | `ios17-test gpu` |
| `agxshim/` | Small shim dylib that lets the iOS 16 A9 Metal driver load under iOS 17 | staged by `ios17-test gpu` |
| `hidwatch/` | Receive-only HID monitor: prints digitizer (touch) events, then a summary (67-touch-t4f-plan.md) | copied into the RAM `/private/var` over SSH by hand; trusted through `storage-test-cdhashes.json` |

The binaries are **not** in the repo. The iOS 17 trust-cache profile
(`profiles/targets/n66ap-21H461/trustcache-extra.json`) pins each one by cdhash, so a rebuild would not run without
updating that profile. `ios17-test import` copies the pinned builds, plus the Apple Metal/compiler libraries the GPU test
needs (extracted from iOS, never redistributed), from the private research folder into `work/`, and refuses unless every
pinned cdhash matches. The battery helper (`tools/battery/`) is built and signed on the Mac by the engine itself.
