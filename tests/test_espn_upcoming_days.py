"""Sem FotMob, a agenda ESPN precisa trazer também os próximos dias."""
import json
import tempfile
import unittest
from pathlib import Path

import coletar
from espn_scoreboard_odds import FOTMOB_TO_ESPN, fixture_espn_code


class UpcomingEspnTest(unittest.TestCase):
    def test_stores_next_days_without_touching_other_data(self):
        def fetcher(code, day):
            if code != 'eng.1':
                return []
            return [{'id': 'espn-eng.1-' + day, 'home': 'A', 'away': 'B', 'phase': 'scheduled'}]
        with tempfile.TemporaryDirectory() as tmp:
            kept = Path(tmp) / '2026-12-25.json'
            kept.write_text(json.dumps({'matches': {'x': {'fixture': {'id': 'x'}, 'odds_quotes': [1]}}}))
            added = coletar.store_upcoming_espn('2026-12-24', Path(tmp), fetcher)
            first = json.loads(kept.read_text())['matches']
            second = json.loads((Path(tmp) / '2026-12-26.json').read_text())['matches']
        self.assertEqual(added, 2)
        self.assertEqual(first['x']['odds_quotes'], [1])
        self.assertIn('espn-eng.1-2026-12-25', first)
        self.assertIn('espn-eng.1-2026-12-26', second)

    def test_empty_day_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(coletar.store_upcoming_espn('2026-12-24', Path(tmp), lambda c, d: []), 0)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_espn_sourced_fixtures_are_mapped_for_odds(self):
        for code in FOTMOB_TO_ESPN.values():
            self.assertEqual(fixture_espn_code({'league': code}), code)


if __name__ == '__main__':
    unittest.main()
