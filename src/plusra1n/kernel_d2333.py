"""D2333 transplant into the existing D2365 allocations; no pool repacking.

DS2's values for the generic PMU transplant in kernel_pmu. They are the original
constants of this stage, so DS2 still reproduces its pinned output hash.
"""

from . import kernel_pmu
from .kernel_pmu import entry_range  # noqa: F401  (kernel_transplant imports it from here)

OLD = 'com.apple.driver.AppleD2365PMU'
NAME = 'com.apple.driver.AppleD2333PMU'

CONFIG = {
    'slot': OLD,
    'donor': NAME,
    'private_bindings': 68,
    'callback': (0xfffffff005d48510, 0xfffffff005c9b5a0),
    'private_vtables': [0xfffffff006ce83a0, 0xfffffff006ffba10, 0xfffffff006ce17a8],
    'removed_relocations': 943,
    'added_relocations': 906,
    'adrp_profile': {'aligned-page': 9, 'destructive-ADD': 510, 'destructive-LDR': 193, 'page-value-veneer': 9},
    'start_log': (b'AppleD2333PMU::start: %s _pmuIICNub: %p built 16:49:38 Jun 21 2022\n\0',
                  b'\x1b[36mDS2 D2333 provider=%s I2C=%p\x1b[0m\n\0'),
    'start_log_call': 0xfffffff006cc30c4,
    'marker': (b'\x1b[32mCH2:%.128s\x1b[0m\n\0', b'\x1b[36mDS2:%.128s\x1b[0m\n\0'),
    'slide_offsets': 379970,
    'kext_count': 230,
}


def bind_private(d, k, profile):
    return kernel_pmu.bind_private(d, k, profile, CONFIG)


def apply(source, donor, profile, work):
    return kernel_pmu.apply(source, donor, profile, work, CONFIG)
