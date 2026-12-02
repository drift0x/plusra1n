"""Small semantic terminal colors; redirected output and logs remain plain."""

import os
import sys

COLORS = {'info': '36', 'success': '32', 'warning': '33', 'error': '31', 'title': '1;36'}


def paint(message, tone='info', stream=None):
    stream = sys.stdout if stream is None else stream
    if 'NO_COLOR' in os.environ or os.environ.get('TERM') == 'dumb' or not stream.isatty():
        return str(message)
    return f'\033[{COLORS[tone]}m{message}\033[0m'


def say(message, tone='info'):
    print(paint(message, tone), flush=True)


# Overall progress for long commands. The app turns "Progress: N% · text" lines into its progress bar (and keeps
# them out of the Log). A command sets the share of the bar each part owns (span); work inside a part reports its own
# 0..1 and lands inside that share, so the bar only moves forward.
_span = (0.0, 1.0)


def progress(inner, text):
    start, end = _span
    fraction = start + (end - start) * max(0.0, min(1.0, float(inner)))
    print(f'Progress: {round(fraction * 100)}% · {text}', flush=True)


def set_span(start, end):
    global _span
    _span = (max(0.0, start), min(1.0, end))


class sub_span:
    """Narrow the current span to [a, b] of itself for a block (e.g. the upload inside the system-image part)."""

    def __init__(self, a, b):
        self.a, self.b = a, b

    def __enter__(self):
        global _span
        self.saved = _span
        start, end = _span
        _span = (start + (end - start) * self.a, start + (end - start) * self.b)

    def __exit__(self, *exc):
        global _span
        _span = self.saved
        return False
