"""As abas 'amanhã' e 'depois de amanhã' precisam receber os jogos."""
import unittest
from datetime import date

from web_export import export_days


class ExportDaysTest(unittest.TestCase):
    def test_two_days_back_and_two_ahead(self):
        self.assertEqual(export_days(date(2026, 12, 24)),
                         {'2026-12-22', '2026-12-23', '2026-12-24', '2026-12-25', '2026-12-26'})


if __name__ == '__main__':
    unittest.main()
