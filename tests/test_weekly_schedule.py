"""Check the weekly schedule without loading warehouse or model clients."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOKS = ('weekly-brand-summary.ipynb', 'weekly-brand-summary_en.ipynb')


def scheduled_period(name, instant, host_offset):
    notebook = json.loads((ROOT / name).read_text(encoding='utf-8'))
    cells = [''.join(cell['source']) for cell in notebook['cells'] if cell['cell_type'] == 'code']
    imports = [line for cell in cells for line in cell.splitlines()
               if line.startswith(('import datetime', 'from datetime import '))]
    schedule = next(cell for cell in cells if 'if now.weekday()' in cell)
    source = '\n'.join(imports + [schedule[schedule.index('now = '):]])

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                host = timezone(timedelta(hours=host_offset))
                return instant.astimezone(host).replace(tzinfo=None)
            return instant.astimezone(tz)

    namespace = {'exit': sys.exit, 'print': lambda *args: None}
    with patch('datetime.datetime', FixedClock):
        try:
            exec(compile(source, name, 'exec'), namespace)
        except SystemExit:
            return None
    return namespace['start_date'], namespace['end_date']


class WeeklyScheduleTests(unittest.TestCase):
    def test_tuesday_boundaries_and_previous_week_in_kst(self):
        # Tuesday, January 5 starts at 15:00 UTC on Monday.
        start = datetime(2027, 1, 4, 15, tzinfo=timezone.utc)
        previous_week = ('2026-12-27', '2027-01-02')
        for name in NOTEBOOKS:
            for host_offset in (-5, 0, 9):
                for seconds, expected in [(-1, None), (0, previous_week),
                                          (86399, previous_week), (86400, None)]:
                    instant = start + timedelta(seconds=seconds)
                    with self.subTest(name=name, host_offset=host_offset, instant=instant):
                        self.assertEqual(scheduled_period(name, instant, host_offset), expected)
