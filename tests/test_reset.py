"""reset-phone-steps: clears phone stages, keeps Mac-only work, saves a backup."""

import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock

from plusra1n.reset import reset_phone_steps


class ResetTests(unittest.TestCase):
    def test_clears_phone_stages_and_keeps_mac_work(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(StringIO()):
            work = Path(temp)
            state = {'schema': 1, 'stages': {'kernel': {}, 'resources': {}, 'capture': {}, 'install-rootfs': {}, 'boot-ios16': {}}}
            (work / 'state.json').write_text(json.dumps(state))
            project = Mock(work=work, read_state=lambda: json.loads((work / 'state.json').read_text()))
            removed = reset_phone_steps(project)
            self.assertEqual(sorted(removed), ['boot-ios16', 'capture', 'install-rootfs'])
            self.assertEqual(sorted(json.loads((work / 'state.json').read_text())['stages']), ['kernel', 'resources'])
            self.assertEqual(len(list(work.glob('state.before-reset-*.json'))), 1)
