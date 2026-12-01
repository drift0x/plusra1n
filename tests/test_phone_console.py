"""Live console: the snapshot-to-new-lines logic (no phone)."""

import unittest

from plusra1n.phone_console import ConsoleDiff, split_snapshot


def ts(n, text='msg'):
    return f'[{n:8.3f}]: {text}'


class ConsoleDiffTests(unittest.TestCase):
    def test_first_snapshot_is_all_new(self):
        d = ConsoleDiff()
        self.assertEqual(d.feed([ts(1), ts(2)], True), ([ts(1), ts(2)], False))

    def test_only_new_lines_after_overlap(self):
        d = ConsoleDiff()
        d.feed([ts(1), ts(2), ts(3)], True)
        self.assertEqual(d.feed([ts(2), ts(3), ts(4), ts(5)], True), ([ts(4), ts(5)], False))

    def test_nothing_new(self):
        d = ConsoleDiff()
        d.feed([ts(1), ts(2)], True)
        self.assertEqual(d.feed([ts(1), ts(2)], True), ([], False))

    def test_repeated_text_is_told_apart_by_timestamp(self):
        d = ConsoleDiff()
        d.feed([ts(1, 'nag'), ts(2, 'nag')], True)
        self.assertEqual(d.feed([ts(2, 'nag'), ts(3, 'nag')], True)[0], [ts(3, 'nag')])

    def test_untimestamped_repeats_use_a_run_of_lines(self):
        d = ConsoleDiff()
        d.feed(['a', 'b', 'a', 'b'], True)
        self.assertEqual(d.feed(['a', 'b', 'a', 'b', 'c'], True)[0], ['c'])

    def test_gap_when_the_ring_moved_on(self):
        d = ConsoleDiff()
        d.feed([ts(1), ts(2)], True)
        self.assertEqual(d.feed([ts(50), ts(51)], True), ([ts(50), ts(51)], True))

    def test_half_written_line_is_held_until_complete(self):
        d = ConsoleDiff()
        self.assertEqual(d.feed([ts(1), '[   2.000]: SEP/OS is al'], False), ([ts(1)], False))
        self.assertEqual(d.partial, '[   2.000]: SEP/OS is al')
        self.assertEqual(d.feed([ts(1), ts(2, 'SEP/OS is alive')], True)[0], [ts(2, 'SEP/OS is alive')])
        self.assertEqual(d.partial, '')

    def test_colours_are_stripped(self):
        d = ConsoleDiff()
        self.assertEqual(d.feed(['\x1b[0;31mred\x1b[0m'], True)[0], ['red'])


class SplitSnapshotTests(unittest.TestCase):
    def test_trailing_empty_line_means_complete(self):
        self.assertEqual(split_snapshot(['a', 'b', '']), (['a', 'b'], True))

    def test_no_trailing_empty_line_means_partial(self):
        self.assertEqual(split_snapshot(['a', 'b']), (['a', 'b'], False))


class ConsoleSessionTests(unittest.TestCase):
    """A whole connected stretch against a fake phone: a local shell whose 'kernel log' grows, then dies mid-line."""

    def test_streams_new_lines_and_reports_the_loss_with_the_half_line(self):
        import io, subprocess, tempfile
        from contextlib import redirect_stdout
        from pathlib import Path
        from types import SimpleNamespace
        from plusra1n.phone_console import Console
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'ring'
            fake = (f'i=0; : > {log}; while [ $i -lt 6 ]; do i=$((i+1)); printf "[%8.3f]: line %d\\n" $i $i >> {log}; '
                    f'cat {log}; printf "\\n@@PLUSRA1N-CONSOLE@@\\n"; sleep 0.05; done; '
                    f'printf "[   7.000]: SEP/OS is al" >> {log}; cat {log}')   # dies mid-snapshot: no end marker
            project = SimpleNamespace(work=Path(tmp), tool=lambda n: n)
            c = Console(project, 2222, 'app', 0.25)
            c.helper = lambda: '/fake/plusra1n-dmesg'
            c.ssh = lambda command, **kw: subprocess.Popen(['sh', '-c', fake], stdout=subprocess.PIPE, text=True, bufsize=1)
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertTrue(c.session())
            records = out.getvalue().splitlines()
            kernel = [r.split('\t', 1)[1] for r in records if r.startswith('K\t')]
            self.assertEqual(kernel, [f'[{i:8.3f}]: line {i}' for i in range(1, 7)])
            self.assertIn('P\t[   7.000]: SEP/OS is al', records)
            self.assertTrue(records[-1].startswith('S\tlost\tThe phone stopped answering'))
            self.assertIn('SEP/OS is al', records[-1])
            c.file.close()
            saved = c.path.read_text()
            self.assertIn('line 6', saved); self.assertIn('[partial] [   7.000]: SEP/OS is al', saved)


class ConsoleLastLineTests(unittest.TestCase):
    def test_blank_lines_do_not_replace_the_last_line(self):
        import io, tempfile
        from contextlib import redirect_stdout
        from pathlib import Path
        from types import SimpleNamespace
        from plusra1n.phone_console import Console
        with tempfile.TemporaryDirectory() as tmp:
            c = Console(SimpleNamespace(work=Path(tmp), tool=lambda n: n), 2222, 'app', 0.25)
            with redirect_stdout(io.StringIO()):
                c.line('[ 79.1]: real line'); c.line('')
            self.assertEqual(c.last_line, '[ 79.1]: real line')
            c.file.close()
