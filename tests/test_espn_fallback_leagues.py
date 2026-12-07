"""Reserva ESPN quando o FotMob falha (401 desde 01/12/2026): cobrir todas as
ligas que o NEXUS já mapeia para a ESPN, não só 16."""
import unittest
from coletar import LEAGUES
from espn_scoreboard_odds import FOTMOB_TO_ESPN


class EspnFallbackTests(unittest.TestCase):
    def test_covers_every_mapped_league(self):
        missing = set(FOTMOB_TO_ESPN.values()) - set(LEAGUES)
        self.assertEqual(missing, set())

    def test_no_duplicates_and_reasonable_size(self):
        self.assertEqual(len(LEAGUES), len(set(LEAGUES)))
        self.assertLessEqual(len(LEAGUES), 60)


if __name__ == "__main__":
    unittest.main()
