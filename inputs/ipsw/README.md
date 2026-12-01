# Local firmware inputs

Copy these archives here for the plusra1n iPhone 6s Plus / iOS 16.1 port.
Names, sizes and hashes must match
`profiles/targets/n66ap-20B82/sources.lock.json`
(or the `n66map-20B82` lock for a TSMC board):

```text
iPhone_5.5_15.8.8_19H422_Restore.ipsw            # stock 6s Plus, 15.8.8
iPad_64bit_TouchID_ASTC_16.1_20B82_Restore.ipsw  # iPad 5 / 16.1 rootfs donor
iPhone_4.7_P3_16.1_20B82_Restore.ipsw            # iPhone 8 / 16.1 resources
```

Archives are never committed. Do not rename an unrelated IPSW to these
filenames; its size, MD5, SHA1, product, build, and BuildIdentity must
match the pinned lock.

Run `./run.sh --target n66ap-20B82 prepare --verify-only --allow-missing`
from the project root (or the same command with `../../run.sh` from this
directory).
