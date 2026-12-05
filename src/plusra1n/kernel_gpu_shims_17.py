"""iOS 17 research: user-client shims so IOGPU.framework 93.40.4 (iOS 17) can drive the re-hosted IOGPUFamily 65.60.1.

Opt-in on top of the GPU stage (ios17-kernel ... --gpu --gpu-shims, apply_gpu_17(shims=True)); REHOST.md "GPU step A/B"
and "GPU kernel shims". Three changes, all derived from the 93 code they replace (plusra1n-research/ios17/2026-12-05-gpu/
step-a/table.md) and placed by fixed, pinned addresses in the G1 output:

1. External traps. 93 overrides IOUserClient::getTargetAndTrapForIndex (vtable slot 185, 0xfffffff005fc91b0 in k17):
   index <= 3 -> *targetP = this, return &table[index] (24-byte IOExternalTrap {object 0, func, adj 0}; the full and
   restricted tables are identical). XNU's iokit_user_client_trap (k17 0xfffffff007830f28) then calls
   func(target, p1..p6). 65 has no traps (slot 185 = XNU default), so slot 185 of IOGPUDeviceUserClient and of
   AGXG5P's AGXDeviceUserClient (which inherits it) points at `gtt` below. The four trap functions are 1:1 ports of
   the 93 ones (0x5fc8d28 / 0x5fc8df4 / 0x5fc8dfc / 0x5fc8e04) onto the 65 internals behind selectors 26, 10, 11, 12:
     trap 0 (p1 queue id, p2 entry size <= 0x40, p3 user pointer): zeroed 0x40 stack entry, copyin(p3, entry, p2),
            look the queue up (65 0x6c6a30c), submit 1 command buffer (65 0x6c71d90), release the queue. Unlike the 93
            trap it also applies selector 26's check that the entry size equals the device's (queue+0x530 -> +0x258),
            so a device entry larger than the 0x40 stack entry can never be read past;
     trap 1 (p1)      -> 65 0x6c69fb4(device, p1)            (selector 10's body);
     trap 2 (p1, p2)  -> 65 0x6c6a83c(device, p1, p2)        (selector 11's body);
     trap 3 (p1, p2, p3 user pointer) -> 65 0x6c6a980(device, p1, p2, &u32) (selector 12's body), then
            copyout(u32 widened to 8 bytes, p3, 8) when it succeeded.
   The table cannot hold link-time pointers (they would need new KASLR slide entries), so `gtt` writes the four
   entries (ADR, slide-independent) into 96 zero bytes of the IOGPUFamily slot's spare __DATA on every call (same
   values every time) and returns a pointer into them.
2. Selector 20 (create IOGPUMTLEvent): 65 {0 scalars in, 2 scalars out} -> 93 {1 scalar in, 0x18-byte struct out
   {id, event value, the input scalar}}. Both dispatch rows (full and restricted table) point at `sel20`, which calls
   the 65 body (65 0x6c6a158, it writes {id, event+0x280} or zeros) with the struct as its scalar-out array and
   stores the input scalar (0 on failure) at +0x10, as the 93 body 0x5fdba08 does. The 65 IOGPUMTLEvent has no field
   for that scalar (93 keeps it at event+0x38): it is only echoed.
3. Kernel commands 11-14 (93's shared-event variants and ResponsibleTaskIDs) fell to processKernelCommand's default,
   which logs and sets the queue's error state (queue+0x520 = 10). The range check's B.HI now goes to `kcmd`: types
   11-14 return without touching the queue (the command is skipped), anything else still takes the default.

Code: 0x1c0 bytes at CAVE in the slot's spare __TEXT_EXEC (after G1's veneers, before the slot's end), committed as
BLOB (sha256-pinned); tests re-assemble shim_source() with Xcode clang and disassemble it. Every callee, the two XNU
functions (copyin/copyout, the targets of 93's import stubs 0x5feb308 / 0x5feb314), every rewritten word and the
cave/table bytes are pinned. RESEARCH: assembled and checked off-phone only; nothing here has run on hardware.
"""
import hashlib
import struct

from .core import require

# G1 places the 65 IOGPUFamily segments at fixed slot addresses (gpu-rehost.json; receipt 'destination').
DONOR_TEXT, SLOT_TEXT = 0xfffffff006c54000, 0xfffffff005fc5000
DONOR_CONST, SLOT_CONST = 0xfffffff006fe9d00, 0xfffffff006e0e600
AGX_DONOR_CONST, AGX_SLOT_CONST = 0xfffffff006ff1a80, 0xfffffff006e16a80
SLOT_TEXT_END = 0xfffffff005feb524           # slot __TEXT_EXEC end (93's extent)
SLOT_DATA, SLOT_DATA_END = 0xfffffff007b34240, 0xfffffff007b34d81
DATA_65_END = 0xfffffff007b34c39             # 65 __DATA (incl. __bss) ends here; the rest of the slot is spare

CAVE = 0xfffffff005feaa00                    # 16-aligned, past G1's veneer end 0xfffffff005fea9e8
TABLE = 0xfffffff007b34c40                   # 4 x 24-byte IOExternalTrap, written at run time by gtt
TABLE_SIZE = 0x60


def slot(donor_va: int) -> int:
    """The G1 address of a 65 IOGPUFamily __TEXT_EXEC address."""
    return donor_va - DONOR_TEXT + SLOT_TEXT


# 65 functions the shims call (donor VA -> first 16 bytes, identical in the donor and after G1).
CALLEES = {
    'sel10': (0xfffffff006c69fb4, 'f44fbea9fd7b01a9fd430091f30300aa'),
    'sel11': (0xfffffff006c6a83c, 'ffc301d1f65704a9f44f05a9fd7b06a9'),
    'sel12': (0xfffffff006c6a980, 'ff4301d1f85f01a9f65702a9f44f03a9'),
    'queue_lookup': (0xfffffff006c6a30c, '004440f95aadff17004840f958adff17'),
    'submit': (0xfffffff006c71d90, 'f85fbca9f65701a9f44f02a9fd7b03a9'),
    'sel20': (0xfffffff006c6a158, 'f657bda9f44f01a9fd7b02a9fd830091'),
}
# processKernelCommand (65 0x6c72c3c): the range check's B.HI, its default (invalid type) and its epilogue.
KCMD_BHI = 0xfffffff006c72c70
KCMD_DEFAULT = 0xfffffff006c72df0
KCMD_EPILOGUE = 0xfffffff006c733ac
KCMD_BHI_OLD = 0x54000c08                    # b.hi 0x...c72df0 (PC-relative, unchanged by G1)
# XNU (k17 21H461, unchanged by every stage): kgpu-in's 93 GOT 0x6e0eb48 / 0x6e0eb50 hold these.
XNU = {'copyin': (0xfffffff007332edc, 'f657bda9f44f01a9fd7b02a9fd830091220300b4f30302aaf40301aaf50300aa'),
       'copyout': (0xfffffff00733334c, 'f657bda9f44f01a9fd7b02a9fd830091c20100b4f30302aaf40301aaf50300aa')}
XNU_DEFAULT_TRAP = 0xfffffff0078255dc        # IOUserClient::getTargetAndTrapForIndex (slot 185 of the 65 clients)

# vtables (address point) and dispatch tables after G1/G2
UC_VTABLE = 0xfffffff006feab18 - DONOR_CONST + SLOT_CONST          # IOGPUDeviceUserClient
AGX_UC_VTABLE = 0xfffffff006ff38d8 - AGX_DONOR_CONST + AGX_SLOT_CONST  # AGXDeviceUserClient (G5P)
TRAP_SLOT = 185
DISPATCH = {'full': 0xfffffff006feb190 - DONOR_CONST + SLOT_CONST,
            'restricted': 0xfffffff006feb640 - DONOR_CONST + SLOT_CONST}
SEL20 = 20
SEL20_OLD = (slot(0xfffffff006c56b80), 0, 0, 2, 0)   # 65: {0 scalars in, 2 scalars out}
SEL20_NEW_COUNTS = (1, 0, 0, 0x18)                    # 93: {1 scalar in, 0x18-byte struct out}

# label -> byte offset in BLOB (tests check them against shim_source())
LABELS = {'gtt': 0x0, 'trap0': 0x58, 'trap1': 0x10c, 'trap2': 0x114, 'trap3': 0x11c, 'sel20': 0x174, 'kcmd': 0x1b0}
BLOB_SIZE = 0x1c0
BLOB_HEX = (
    '5f0c007168020054200000f949da00d0290131912a0200103f2900a93f0900f96a0700103fa901a93f1500f94a070010'
    '3f2903a93f2100f92a0700103fa904a93f2d00f90a0380524024aa9bc0035fd6000080d2c0035fd6ffc301d1f65704a9'
    'f44f05a9fd7b06a9fd830191ff7f00a9ff7f01a9ff7f02a9ff7f03a9535880521300bc725f0001f168030054430300b4'
    'f40302aaf50301aaf60300aae00303aae10300910e214d9460020035c09240f9e10315aa16c2ff97e00100b4f50300aa'
    '089842f9085942b99f0208ebc1000054e103009122008052e30314aaade0ff97f30300aaa80240f9081540f9e00315aa'
    '00013fd6e00313aafd7b46a9f44f45a9f65744a9ffc30191c0035fd6009040f929c1ff17009040f949c3ff17ffc300d1'
    'f44f01a9fd7b02a9fd830091f30303aaff0f00b9009040f9e333009191c3ff97f40300aae0000035e80f40b9e80300f9'
    'e0030091e10313aa02018052fc214d94e00314aafd7b42a9f44f41a9ffc30091c0035fd6f44fbea9fd7b01a9fd430091'
    '532c40f9481040f9140140f9009040f9e10313aa71c1ff971f00007188029f9a680a00f9fd7b41a9f44fc2a8c0035fd6'
    '092f00513f0d0071a9bffc548de4ff17'
)
BLOB_SHA256 = 'e4ea3dcd942158e5fa25db6dac4ca6d13a7c427fa510da5bef2623fc457491fe'


def _source_lines() -> list[tuple[str, str | None]]:
    """(instruction, external target name or None). External targets are written `.+delta` / `.inst` by
    shim_source()."""
    return [
        # gtt: IOExternalTrap *getTargetAndTrapForIndex(this x0, IOService **targetP x1, UInt32 index w2)
        ('gtt:', None),
        ('cmp w2, #0x3', None),
        ('b.hi 9f', None),
        ('str x0, [x1]', None),
        ('ADRP x9 TABLE', 'TABLE'),
        ('add x9, x9, #{TABLE_LO}', None),
        ('adr x10, trap0', None),
        ('stp xzr, x10, [x9, #0x0]', None),
        ('str xzr, [x9, #0x10]', None),
        ('adr x10, trap1', None),
        ('stp xzr, x10, [x9, #0x18]', None),
        ('str xzr, [x9, #0x28]', None),
        ('adr x10, trap2', None),
        ('stp xzr, x10, [x9, #0x30]', None),
        ('str xzr, [x9, #0x40]', None),
        ('adr x10, trap3', None),
        ('stp xzr, x10, [x9, #0x48]', None),
        ('str xzr, [x9, #0x58]', None),
        ('mov w10, #0x18', None),
        ('umaddl x0, w2, w10, x9', None),
        ('ret', None),
        ('9:', None),
        ('mov x0, #0x0', None),
        ('ret', None),
        # trap0(this, p1 queue id, p2 entry size, p3 user entry): 93 0x5fc8d28 on the 65 selector-26 internals
        ('trap0:', None),
        ('sub sp, sp, #0x70', None),
        ('stp x22, x21, [sp, #0x40]', None),
        ('stp x20, x19, [sp, #0x50]', None),
        ('stp x29, x30, [sp, #0x60]', None),
        ('add x29, sp, #0x60', None),
        ('stp xzr, xzr, [sp, #0x0]', None),
        ('stp xzr, xzr, [sp, #0x10]', None),
        ('stp xzr, xzr, [sp, #0x20]', None),
        ('stp xzr, xzr, [sp, #0x30]', None),
        ('mov w19, #0x2c2', None),
        ('movk w19, #0xe000, lsl #16', None),
        ('cmp x2, #0x40', None),
        ('b.hi 8f', None),
        ('cbz x3, 8f', None),
        ('mov x20, x2', None),
        ('mov x21, x1', None),
        ('mov x22, x0', None),
        ('mov x0, x3', None),
        ('mov x1, sp', None),
        ('bl copyin', 'copyin'),                     # copyin(user p3, entry, p2)
        ('cbnz w0, 8f', None),
        ('ldr x0, [x22, #0x120]', None),             # device
        ('mov x1, x21', None),
        ('bl queue_lookup', 'queue_lookup'),         # retained queue or 0
        ('cbz x0, 8f', None),
        ('mov x21, x0', None),
        ('ldr x8, [x0, #0x530]', None),              # selector 26's entry-size check (queue->device +0x258)
        ('ldr w8, [x8, #0x258]', None),
        ('cmp x20, x8', None),
        ('b.ne 7f', None),
        ('mov x1, sp', None),
        ('mov w2, #0x1', None),
        ('mov x3, x20', None),
        ('bl submit', 'submit'),                     # submit(queue, entry, 1, size)
        ('mov x19, x0', None),
        ('7:', None),
        ('ldr x8, [x21]', None),                     # queue->release()
        ('ldr x8, [x8, #0x28]', None),
        ('mov x0, x21', None),
        ('blr x8', None),
        ('8:', None),
        ('mov x0, x19', None),
        ('ldp x29, x30, [sp, #0x60]', None),
        ('ldp x20, x19, [sp, #0x50]', None),
        ('ldp x22, x21, [sp, #0x40]', None),
        ('add sp, sp, #0x70', None),
        ('ret', None),
        # trap1 / trap2: tail calls, as 93 0x5fc8df4 / 0x5fc8dfc
        ('trap1:', None),
        ('ldr x0, [x0, #0x120]', None),
        ('b sel10', 'sel10'),
        ('trap2:', None),
        ('ldr x0, [x0, #0x120]', None),
        ('b sel11', 'sel11'),
        # trap3(this, p1, p2, p3 user u64): 93 0x5fc8e04
        ('trap3:', None),
        ('sub sp, sp, #0x30', None),
        ('stp x20, x19, [sp, #0x10]', None),
        ('stp x29, x30, [sp, #0x20]', None),
        ('add x29, sp, #0x20', None),
        ('mov x19, x3', None),
        ('str wzr, [sp, #0xc]', None),
        ('ldr x0, [x0, #0x120]', None),
        ('add x3, sp, #0xc', None),
        ('bl sel12', 'sel12'),
        ('mov x20, x0', None),
        ('cbnz w0, 6f', None),
        ('ldr w8, [sp, #0xc]', None),
        ('str x8, [sp]', None),
        ('mov x0, sp', None),
        ('mov x1, x19', None),
        ('mov w2, #0x8', None),
        ('bl copyout', 'copyout'),
        ('6:', None),
        ('mov x0, x20', None),
        ('ldp x29, x30, [sp, #0x20]', None),
        ('ldp x20, x19, [sp, #0x10]', None),
        ('add sp, sp, #0x30', None),
        ('ret', None),
        # sel20(this x0, reference x1, IOExternalMethodArguments *x2): 93 shape on the 65 body
        ('sel20:', None),
        ('stp x20, x19, [sp, #-0x20]!', None),
        ('stp x29, x30, [sp, #0x10]', None),
        ('add x29, sp, #0x10', None),
        ('ldr x19, [x2, #0x58]', None),              # structureOutput (0x18 bytes, size checked by the dispatch row)
        ('ldr x8, [x2, #0x20]', None),               # scalarInput
        ('ldr x20, [x8]', None),
        ('ldr x0, [x0, #0x120]', None),              # device
        ('mov x1, x19', None),
        ('bl sel20', 'sel20'),                       # writes {id, event value} or zeros
        ('cmp w0, #0x0', None),
        ('csel x8, x20, xzr, eq', None),
        ('str x8, [x19, #0x10]', None),
        ('ldp x29, x30, [sp, #0x10]', None),
        ('ldp x20, x19, [sp], #0x20', None),
        ('ret', None),
        # kcmd: processKernelCommand's B.HI (type - 2 > 8) lands here; w24 = type
        ('kcmd:', None),
        ('sub w9, w24, #0xb', None),
        ('cmp w9, #0x3', None),
        ('b.ls kcmd_epilogue', 'kcmd_epilogue'),     # 11..14: skip the command, queue untouched
        ('b kcmd_default', 'kcmd_default'),          # anything else: the original invalid-type path
    ]


def targets() -> dict[str, int]:
    out = {name: slot(va) for name, (va, _) in CALLEES.items()}
    out.update({name: va for name, (va, _) in XNU.items()})
    out.update(kcmd_epilogue=slot(KCMD_EPILOGUE), kcmd_default=slot(KCMD_DEFAULT))
    return out


def _adrp(rd: int, pc: int, target: int) -> int:
    imm = ((target & ~0xfff) - (pc & ~0xfff)) >> 12
    require(-(1 << 20) <= imm < (1 << 20), 'ADRP out of range.')
    imm &= 0x1fffff
    return 0x90000000 | ((imm & 3) << 29) | ((imm >> 2) << 5) | rd


def shim_source(base: int = CAVE) -> tuple[str, dict[str, int]]:
    """Assembly for clang (arm64): external targets as `.+delta` from `base`, ADRP as `.inst`. Returns (source,
    label offsets)."""
    far, lines, labels, pc = targets(), ['.text', '.p2align 2', '.globl _gpu_shims', '_gpu_shims:'], {}, 0
    for text, ext in _source_lines():
        if text.endswith(':'):
            if not text[0].isdigit():
                labels[text[:-1]] = pc
            lines.append(text)
            continue
        if ext == 'TABLE':
            lines.append(f'.inst {_adrp(9, base + pc, TABLE):#010x}  // adrp x9, {TABLE & ~0xfff:#x}')
        elif ext:
            op = text.split()[0]
            lines.append(f'{op} .{"+" if far[ext] >= base + pc else "-"}{abs(far[ext] - base - pc):#x}  // {ext} {far[ext]:#x}')
        else:
            lines.append(text.replace('{TABLE_LO}', f'{TABLE & 0xfff:#x}'))
        pc += 4
    return '\n'.join(lines) + '\n', {**labels, 'size': pc}


def kcmd_branch() -> int:
    """The B.HI at processKernelCommand's range check, redirected to kcmd (same condition, HI)."""
    at, to = slot(KCMD_BHI), CAVE + LABELS['kcmd']
    delta = (to - at) // 4
    require(-(1 << 18) <= delta < (1 << 18), 'kcmd is out of B.cond range.')
    return 0x54000008 | ((delta & 0x7ffff) << 5)


def blob() -> bytes:
    data = bytes.fromhex(BLOB_HEX)
    require(hashlib.sha256(data).hexdigest() == BLOB_SHA256, 'The GPU shim blob does not match its pinned sha256.')
    return data


def _q(kc, va: int) -> int:
    return struct.unpack('<Q', kc.read(va, 8))[0]


def check_sites(kc, g1_receipt: dict | None = None) -> dict:
    """Refuse unless the G1/G2 output is laid out exactly as the shims were derived against."""
    if g1_receipt is not None:
        dest = g1_receipt['destination']
        require(int(dest['__TEXT_EXEC']['addr'], 16) == SLOT_TEXT and int(dest['__DATA_CONST']['addr'], 16) == SLOT_CONST
                and int(dest['__DATA']['addr'], 16) == SLOT_DATA, 'GPU shims: G1 did not place IOGPUFamily where pinned.')
        require(int(dest['__DATA']['addr'], 16) + dest['__DATA']['size'] == DATA_65_END and
                int(g1_receipt['veneer_end'], 16) <= CAVE, 'GPU shims: the slot spare is not where pinned.')
    size = len(blob())
    require(CAVE + size <= SLOT_TEXT_END, 'GPU shims: the code does not fit the slot __TEXT_EXEC.')
    require(kc.read(CAVE - 0x10, size + 0x10) == bytes(size + 0x10), 'GPU shims: the __TEXT_EXEC cave is not zero.')
    require(DATA_65_END <= TABLE and TABLE + TABLE_SIZE <= SLOT_DATA_END and TABLE % 16 == 0,
            'GPU shims: the trap table is not in the spare slot __DATA.')
    require(kc.read(TABLE, TABLE_SIZE) == bytes(TABLE_SIZE), 'GPU shims: the trap table bytes are not zero.')
    for name, (va, pin) in {**{k: (slot(v), p) for k, (v, p) in CALLEES.items()}, **XNU}.items():
        if pin:
            require(kc.read(va, len(pin) // 2).hex() == pin, f'GPU shims: {name} at {va:#x} is not the pinned code.')
    require(struct.unpack('<I', kc.read(slot(KCMD_BHI), 4))[0] == KCMD_BHI_OLD,
            'GPU shims: processKernelCommand range check is not the pinned B.HI.')
    for vt in (UC_VTABLE, AGX_UC_VTABLE):
        require(_q(kc, vt + 8 * TRAP_SLOT) == XNU_DEFAULT_TRAP,
                f'GPU shims: vtable {vt:#x} slot {TRAP_SLOT} is not XNU\'s default getTargetAndTrapForIndex.')
    for name, table in DISPATCH.items():
        row = struct.unpack('<Q4I', kc.read(table + 24 * SEL20, 24))
        require(row == SEL20_OLD, f'GPU shims: the {name} selector-20 dispatch row is not the 65 one.')
    # the four rewritten pointer words must already be KASLR-slid (the shims add no slide entries), and no slide
    # entry may land in the trap table (gtt writes slid ADR values there at run time)
    from .kernel_chestnut import relocations
    start, offsets = relocations(kc)
    slid = set(offsets)
    for va in pointer_words():
        require(va - start in slid, f'GPU shims: {va:#x} is not in _PrelinkLinkKASLROffsets.')
    require(not any(TABLE <= start + o < TABLE + TABLE_SIZE for o in offsets), 'GPU shims: a slide entry lands in the trap table.')
    return {'cave': hex(CAVE), 'size': size, 'table': hex(TABLE)}


def pointer_words() -> list[int]:
    return [vt + 8 * TRAP_SLOT for vt in (UC_VTABLE, AGX_UC_VTABLE)] + [t + 24 * SEL20 for t in DISPATCH.values()]


def expected_writes() -> dict[int, bytes]:
    """VA -> the bytes apply_shims writes there."""
    out = {CAVE: blob(), slot(KCMD_BHI): struct.pack('<I', kcmd_branch())}
    for vt in (UC_VTABLE, AGX_UC_VTABLE):
        out[vt + 8 * TRAP_SLOT] = struct.pack('<Q', CAVE + LABELS['gtt'])
    for table in DISPATCH.values():
        out[table + 24 * SEL20] = struct.pack('<Q4I', CAVE + LABELS['sel20'], *SEL20_NEW_COUNTS)
    return out


def check_applied(before: bytes, kc) -> int:
    """After apply_shims: exactly the expected bytes changed (compared block-wise against `before`). Returns the
    number of changed bytes."""
    after = kc.data
    require(len(before) == len(after), 'GPU shims changed the kernel size.')
    allowed = {}
    for va, raw in expected_writes().items():
        off = kc.offset(va)
        require(after[off:off + len(raw)] == raw, f'GPU shims: {va:#x} does not hold the shim bytes.')
        allowed.update({off + i: True for i in range(len(raw))})
    changed, block = 0, 1 << 16
    for start in range(0, len(after), block):
        if before[start:start + block] != after[start:start + block]:
            for i in range(start, min(start + block, len(after))):
                if before[i] != after[i]:
                    require(i in allowed, f'GPU shims changed an unexpected byte at file offset {i:#x}.')
                    changed += 1
    return changed


def apply_shims(data: bytearray, kc, g1_receipt: dict | None = None) -> dict:
    """Write the shims into `data` (the bytes `kc` was read from: the G1-G3 output). Returns the record."""
    record = check_sites(kc, g1_receipt)
    code = blob()

    require(len(code) == BLOB_SIZE and data == kc.data, 'GPU shims: the bytes are not the kernel that was checked.')
    for va, raw in expected_writes().items():
        off = kc.offset(va)
        data[off:off + len(raw)] = raw
    record.update(blob_sha256=BLOB_SHA256, words={
        'trap_slot': [hex(vt + 8 * TRAP_SLOT) for vt in (UC_VTABLE, AGX_UC_VTABLE)],
        'sel20_rows': [hex(t + 24 * SEL20) for t in DISPATCH.values()], 'kcmd_bhi': hex(slot(KCMD_BHI))})
    return record
