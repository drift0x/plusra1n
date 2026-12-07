"""Mac-side USB timeline for a boot that has no console yet (iOS 17 storage boots).

Why (F1, 2026-12-06): after `bootx` the phone stayed blank and every SSH probe failed with
`kex_exchange_identification: read: Connection reset by peer`. That message is produced by the Mac's own iproxy (it
accepts the TCP connection, finds no usbmux device or no listener on the phone, and closes), so it says nothing about
the phone. What does tell the boot stages apart without touching the phone is what the Mac sees on USB:

- iBoot (DFU / Recovery) presents Apple PIDs 0x1227 / 0x1280-0x1283;
- when iBoot jumps to the kernel it drops off USB (iOS 16 precedent in PORTING_NOTES: "Recovery at +9 s -> off USB at
  +13 s (kernel)");
- a running kernel comes back as a normal Apple device (usbmux) only once USERSPACE gives its USB device controller a
  description (IOUSBDeviceControllerSetDescription). Correction (F2, 2026-12-07): the kernel never does this by
  itself. On a stock iOS 17 boot configd's USBDeviceConfiguration plugin does it after lockdownd is up; on the SSH
  ramdisks restored_external does it; on the plusra1n storage boots plusra1n-usb does it, with USB serial
  "plusra1n-ios17" (recorded below as ios_serials, so the Mac shows who brought USB up).

So "Recovery the whole time" = the kernel was never started (bootx refused); "off USB and never back" = the kernel ran
but nothing in userspace set a USB description (or the kernel stopped / holds a panic: read the screen, including the
plusra1n-usb lines); "normal device but no SSH" = kernel + IOKit + the description are up, SSH did not answer.
F2's screen (2026-12-07) showed the kernel and launchd well past early boot while the Mac saw no device at all.
Sampling is read-only (`ioreg -p IOUSB`), one call per second, not logged per call.
"""
import re
import subprocess
import threading
import time

APPLE_VID = 0x05AC
DFU_PIDS = {0x1227}
RECOVERY_PIDS = {0x1280, 0x1281, 0x1282, 0x1283}

_DEVICE = re.compile(r'\+-o ')
_VID = re.compile(r'"idVendor" = (\d+)')
_PID = re.compile(r'"idProduct" = (\d+)')
_SERIAL = re.compile(r'"USB Serial Number" = "([^"]*)"')


def apple_modes(ioreg_text: str) -> tuple:
    """Sorted tuple of the Apple mobile-device modes in `ioreg -p IOUSB -l -w0` output: 'DFU', 'Recovery', 'iOS'."""
    modes = set()
    for block in _DEVICE.split(ioreg_text)[1:]:
        vid, pid = _VID.search(block), _PID.search(block)
        if not vid or not pid or int(vid.group(1)) != APPLE_VID:
            continue
        product = int(pid.group(1))
        if product in DFU_PIDS:
            modes.add('DFU')
        elif product in RECOVERY_PIDS:
            modes.add('Recovery')
        elif 0x1200 <= product <= 0x12FF:
            modes.add('iOS')
    return tuple(sorted(modes))


def ios_serials(ioreg_text: str) -> tuple:
    """Sorted USB serial numbers of Apple devices in normal (iOS) mode: 'plusra1n-ios17' = plusra1n-usb set the
    description; a 40-hex UDID = configd did (stock path); an 'SSHRD_Script ...' string = the SSH ramdisk shim."""
    serials = set()
    for block in _DEVICE.split(ioreg_text)[1:]:
        vid, pid, serial = _VID.search(block), _PID.search(block), _SERIAL.search(block)
        if vid and pid and serial and int(vid.group(1)) == APPLE_VID and 0x1200 <= int(pid.group(1)) <= 0x12FF \
                and int(pid.group(1)) not in DFU_PIDS | RECOVERY_PIDS:
            serials.add(serial.group(1))
    return tuple(sorted(serials))


def label(modes: tuple) -> str:
    return '+'.join(modes) if modes else 'none'


def read_ioreg() -> str:
    return subprocess.run(['ioreg', '-p', 'IOUSB', '-l', '-w0'], capture_output=True, text=True, timeout=10).stdout


class UsbTimeline:
    """Background sampler: records (seconds since start, modes) each time the set of Apple USB modes changes."""

    def __init__(self, reader=read_ioreg, interval: float = 1.0, clock=time.monotonic, on_change=None):
        self.reader, self.interval, self.clock, self.on_change = reader, interval, clock, on_change
        self.events: list[tuple[float, tuple]] = []
        self.serials: set = set()
        self.errors = 0
        self._stop = threading.Event()
        self._thread = None
        self._start = None

    def sample(self):
        try:
            text = self.reader()
            modes = apple_modes(text)
            self.serials.update(ios_serials(text))
        except Exception:  # noqa: BLE001 -- diagnostics only; never break the boot flow
            self.errors += 1
            return
        if not self.events or self.events[-1][1] != modes:
            at = round(self.clock() - self._start, 1)
            self.events.append((at, modes))
            if self.on_change:
                self.on_change(at, modes)

    def _run(self):
        while not self._stop.is_set():
            self.sample()
            self._stop.wait(self.interval)

    def __enter__(self):
        self._start = self.clock()
        self._thread = threading.Thread(target=self._run, name='usb-timeline', daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=15)
        return False

    def record(self) -> dict:
        return {'events': [[at, label(modes)] for at, modes in self.events], 'sample_errors': self.errors,
                'ios_serials': sorted(self.serials), 'verdict': verdict(self.events)}


def verdict(events: list) -> str:
    """One-line reading of a post-bootx USB timeline (see the module docstring)."""
    if not events:
        return 'no USB samples (ioreg unavailable?)'
    states = [label(modes) for _, modes in events]
    if any('iOS' in state for state in states):
        return ('kernel ran: a normal Apple USB device (usbmux) appeared, so the kernel and its USB stack are up; '
                'if SSH did not answer, the stop is in userspace (launchd / early-boot task / dropbear)')
    if states == ['Recovery']:
        return ('iBoot never released USB (Recovery the whole time): the kernel was NOT started; bootx was refused '
                '(check the kernelcache image: complzss + 0xC000 Mach-O monitor trailer)')
    if states[-1] == 'none':
        last_iboot = max((index for index, state in enumerate(states) if state in ('Recovery', 'DFU')), default=-1)
        gone = events[last_iboot + 1][0]
        return (f'iBoot handed off (off USB from +{gone:.0f} s) and no USB device came back: the kernel ran, but '
                'nothing in userspace set a USB description (plusra1n-usb / configd), or the kernel stopped or holds '
                'a panic (read the screen: plusra1n-usb lines, fb-ladder bands)')
    if states[-1] == 'Recovery' and 'none' in states:
        return ('back in Recovery after a USB gap: with panic-wait-forever + debug= a kernel panic holds instead of '
                'rebooting, so this most likely means bootx was refused and iBEC re-enumerated; compare SRTG/NONC in '
                'post_boot_irecovery with the pre-bootx query')
    return f'unclassified USB sequence: {" -> ".join(states)}'
