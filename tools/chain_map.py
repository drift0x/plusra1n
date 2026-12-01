"""Research: translate addresses between two builds of the same kexts, with a proof per address.

Rules, strongest first; every result records the rule that proved it:
* name      - the address carries a symbol that exists in both kernels
* identical - the owner kext has equal segment sizes and masked-identical code in
              both kernels (same build at another load address): plain offset
* unique    - code: a unique masked match (25 instructions) in the same owner
* anchored  - code with several masked matches: the candidate whose offset equals
              that of the nearest uniquely proven neighbours on both sides
* data      - data in an owner whose segment has equal size: plain offset
Anything else raises; nothing is guessed.

usage (module): Chain(src_kc, dst_kc).map(va) -> (new_va, rule)
"""
import bisect
import struct

from plusra1n.kernel_chestnut import symbols
from port_sites import find_site, mask, text_exec, words
from transplant_imports import owners


class ChainError(Exception):
    pass


class Chain:
    def __init__(self, src, dst):
        self.src, self.dst = src, dst
        self.sn, self.sa = symbols(src)
        self.dn, _ = symbols(dst)
        self.owner = owners(src)
        self._identical = {}
        self._anchors = {}   # kext -> sorted [(src_va, dst_va)] proven unique/name matches

    def identical(self, kext):
        if kext not in self._identical:
            ok = kext != 'XNU' and kext in self.src.kexts and kext in self.dst.kexts
            if ok:
                a = {s['name']: s['size'] for s in self.src.ksegments(kext)}
                b = {s['name']: s['size'] for s in self.dst.ksegments(kext)}
                ok = a == b
            if ok:
                _, ra = text_exec(self.src, kext)
                _, rb = text_exec(self.dst, kext)
                ok = [mask(x) for x in words(ra)] == [mask(x) for x in words(rb)]
            self._identical[kext] = ok
        return self._identical[kext]

    def _segment(self, kc, kext, seg):
        if kext == 'XNU':
            return next(s for s in kc.segments if s['name'] == seg)
        return next(s for s in kc.ksegments(kext) if s['name'] == seg)

    def _remember(self, kext, a, b):
        bisect.insort(self._anchors.setdefault(kext, []), (a, b))

    def map(self, va):
        names = [n for n in self.sa.get(va, []) if n in self.dn]
        if names:
            targets = {self.dn[n] for n in names}
            if len(targets) != 1:
                raise ChainError(f'{va:#x}: names disagree {names}')
            result = targets.pop()
            self._remember(self.owner(va)[0], va, result)
            return result, 'name'
        kext, seg = self.owner(va)
        if seg == '?':
            raise ChainError(f'{va:#x}: outside every segment')
        if self.identical(kext):
            s, d = self._segment(self.src, kext, seg), self._segment(self.dst, kext, seg)
            return d['addr'] + va - s['addr'], 'identical'
        if seg == '__TEXT_EXEC':
            status, where, _ = find_site(self.src, self.dst, kext, va, before=0, after=24)
            if status == 'FOUND':
                self._remember(kext, va, where)
                return where, 'unique'
            if status == 'AMBIGUOUS':
                anchors = self._anchors.get(kext, [])
                i = bisect.bisect_left(anchors, (va, 0))
                before = anchors[i - 1] if i else None
                after = anchors[i] if i < len(anchors) else None
                if before and after and before[1] - before[0] == after[1] - after[0]:
                    guess = va + before[1] - before[0]
                    if guess in where:
                        return guess, 'anchored'
                raise ChainError(f'{va:#x} ({kext}): ambiguous and not anchored')
            raise ChainError(f'{va:#x} ({kext}): no masked match')
        s, d = self._segment(self.src, kext, seg), self._segment(self.dst, kext, seg)
        if s['size'] != d['size']:
            raise ChainError(f'{va:#x}: {kext} {seg} size differs')
        return d['addr'] + va - s['addr'], 'data'

    def map_all(self, addresses):
        """Two passes: unique and named matches first, so anchors exist for the rest."""
        out, rules, pending = {}, {}, []
        for va in addresses:
            try:
                out[va], rules[va] = self.map(va)
            except ChainError:
                pending.append(va)
        errors = []
        for va in pending:
            try:
                out[va], rules[va] = self.map(va)
            except ChainError as exc:
                errors.append(str(exc))
        return out, rules, errors
