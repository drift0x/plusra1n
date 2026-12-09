"""F1 (2026-12-06) visibility review: the storage boot must refuse a kernelcache iBEC rejects (no KPP monitor trailer),
and the post-bootx USB timeline must tell 'bootx refused' from 'kernel ran' from 'userspace silent'."""
import struct
import unittest
from pathlib import Path

from plusra1n import kernel_ios17
from plusra1n.core import PortError
from plusra1n.img4 import pack
from plusra1n.usb_timeline import UsbTimeline, apple_modes, ios_serials, verdict

ROOT = Path(__file__).resolve().parents[1]
STREAM = b'\x11' * 64


def im4p(trailer: bytes, magic=b'complzss') -> bytes:
    header = magic + struct.pack('>IIII', 1, 4096, len(STREAM), 1) + b'\0' * (kernel_ios17.LZSS_HEADER - 24)
    body = pack(0x16, b'IM4P') + pack(0x16, b'rkrn') + pack(0x16, b'test') + pack(4, header + STREAM + trailer)
    return pack(0x30, body)


def img4(payload: bytes) -> bytes:
    ticket = pack(0x30, pack(0x16, b'IM4M') + pack(2, b'\0'))
    return pack(0x30, pack(0x16, b'IMG4') + payload + pack(0xA0, ticket))


MONITOR = bytes.fromhex('cffaedfe') + b'\x07' * (0xC000 - 4)


class MonitorTrailerTests(unittest.TestCase):
    def test_report_on_im4p_and_img4(self):
        for wrapper in (lambda x: x, img4):
            report = kernel_ios17.monitor_trailer_report(wrapper(im4p(MONITOR)))
            self.assertEqual((report['format'], report['trailer'], report['macho']), ('complzss', 0xC000, True))
            self.assertEqual(kernel_ios17.monitor_trailer_report(wrapper(im4p(b'')))['trailer'], 0)

    def test_refuses_what_ibec_refused_on_hardware(self):
        # F1: no trailer; 2026-12-02: no trailer and a zero block both dropped back to Recovery.
        for trailer in (b'', b'\0' * 0xC000):
            with self.assertRaises(PortError):
                kernel_ios17.require_monitor_trailer(img4(im4p(trailer)))
        with self.assertRaises(PortError):
            kernel_ios17.require_monitor_trailer(img4(im4p(MONITOR, magic=b'bvx2abcd')))
        self.assertTrue(kernel_ios17.require_monitor_trailer(img4(im4p(MONITOR)))['macho'])

    def test_e3_build_and_storage_paths_use_the_guard(self):
        build = (ROOT / 'src/plusra1n/kernel_ios17.py').read_text()
        self.assertIn("if pcie == 'e3' and fmt == 'lzss' and trailer == 'none':", build)
        boot = (ROOT / 'src/plusra1n/boot17.py').read_text()
        self.assertIn("kstage.get('trailer') == 'monitor16'", boot)
        self.assertEqual(boot.count('require_monitor_trailer('), 2)      # bundle build + before sending
        self.assertIn("'usb_timeline'", boot)


IOREG_DFU = '''+-o Root  <class IORegistryEntry, id 0x100000100, retain 34>
  +-o AppleEmbeddedUSBXHCIASMedia3142@02000000  <class AppleEmbeddedUSBXHCIASMedia3142>
    +-o USB Optical Mouse@02300000  <class IOUSBHostDevice>
    |   {
    |     "idProduct" = 49271
    |     "USB Product Name" = "USB Optical Mouse"
    |     "idVendor" = 1133
    |   }
    +-o Apple Mobile Device (DFU Mode)@02400000  <class IOUSBHostDevice>
          "USB Product Name" = "Apple Mobile Device (DFU Mode)"
          "idVendor" = 1452
          "idProduct" = 4647
'''


def ioreg_with(pid: int) -> str:
    return IOREG_DFU.replace('"idProduct" = 4647', f'"idProduct" = {pid}')


class UsbTimelineTests(unittest.TestCase):
    def test_modes_from_real_ioreg_layout(self):
        self.assertEqual(apple_modes(IOREG_DFU), ('DFU',))
        self.assertEqual(apple_modes(ioreg_with(0x1281)), ('Recovery',))
        self.assertEqual(apple_modes(ioreg_with(0x12A8)), ('iOS',))
        self.assertEqual(apple_modes(IOREG_DFU.split('+-o Apple')[0]), ())   # mouse only

    def test_ios_serials_name_who_set_the_usb_description(self):
        normal = ioreg_with(0x12A8).replace('"idProduct" = 4776',
                                            '"idProduct" = 4776\n          "USB Serial Number" = "plusra1n-ios17"')
        self.assertEqual(ios_serials(normal), ('plusra1n-ios17',))
        dfu = IOREG_DFU.replace('"idProduct" = 4647', '"idProduct" = 4647\n          "USB Serial Number" = "CPID:8000"')
        self.assertEqual(ios_serials(dfu), ())                                 # iBoot modes are not counted
        self.assertEqual(ios_serials(IOREG_DFU.split('+-o Apple')[0]), ())    # mouse only

    def test_verdicts(self):
        rec, ios, none = ('Recovery',), ('iOS',), ()
        self.assertIn('NOT started', verdict([(0.2, rec)]))
        self.assertIn('nothing in userspace set a USB description', verdict([(0.2, rec), (2.0, none)]))
        self.assertIn('off USB from +0 s', verdict([(0.2, none)]))
        self.assertIn('userspace', verdict([(0.2, rec), (2.0, none), (14.0, ios)]))
        self.assertIn('bootx was refused', verdict([(0.2, rec), (1.0, none), (3.0, rec)]))
        self.assertIn('no USB samples', verdict([]))

    def test_sampler_records_only_changes_and_survives_errors(self):
        script = iter([ioreg_with(0x1281), ioreg_with(0x1281), RuntimeError, '', '', ioreg_with(0x12A8)])
        ticks = iter(range(100))

        def reader():
            item = next(script)
            if item is RuntimeError:
                raise RuntimeError('ioreg failed')
            return item
        timeline = UsbTimeline(reader=reader, clock=lambda: float(next(ticks)))
        timeline._start = timeline.clock()
        for _ in range(6):
            timeline.sample()
        record = timeline.record()
        self.assertEqual([state for _, state in record['events']], ['Recovery', 'none', 'iOS'])
        self.assertEqual(record['sample_errors'], 1)
        self.assertIn('kernel ran', record['verdict'])
        self.assertEqual(record['ios_serials'], [])


if __name__ == '__main__':
    unittest.main()
