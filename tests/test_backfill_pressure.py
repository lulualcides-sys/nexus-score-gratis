import unittest

import fotmob_detail_backfill as fb


def packet(points):
    if points is False:
        return {'content': {'momentum': False}}
    return {'content': {'matchFacts': {'momentum': {'main': {'data': [
        {'minute': m, 'value': v} for m, v in points]}}}}}


def row(points=None, phase='finished', state=None):
    r = {'fixture': {'phase': phase}, 'thermometer': {'points': [
        {'minute': m, 'value': v} for m, v in (points or [])]}}
    if state:
        r['momentum_diagnostic'] = {'state': state}
    return r


class PressureBackfill(unittest.TestCase):
    def test_partial_curve_is_a_gap(self):
        self.assertTrue(fb.pressure_gap(row([(m, 1) for m in range(1, 31)])))

    def test_empty_finished_is_a_gap(self):
        self.assertTrue(fb.pressure_gap(row([])))

    def test_complete_curve_is_not_a_gap(self):
        self.assertFalse(fb.pressure_gap(row([(m, 1) for m in range(1, 91)])))

    def test_source_without_momentum_is_not_retried(self):
        self.assertFalse(fb.pressure_gap(row([], state='not_provided')))

    def test_fill_completes_partial_curve_keeping_old_points(self):
        r = row([(m, 7) for m in range(1, 31)])
        added = fb.fill_pressure(r, packet([(m, 2) for m in range(1, 91)]))
        pts = r['thermometer']['points']
        self.assertEqual(len(pts), 90)
        self.assertEqual(added, 60)
        self.assertEqual(r['momentum_diagnostic']['state'], 'observed')

    def test_fill_never_invents(self):
        r = row([])
        self.assertEqual(fb.fill_pressure(r, packet(False)), 0)
        self.assertEqual(r['thermometer']['points'], [])
        self.assertEqual(r['momentum_diagnostic']['state'], 'not_provided')



class RetryWindow(unittest.TestCase):
    KICK = 1_795_969_800

    def finished(self, points):
        r = row([(m, 1) for m in range(1, points + 1)])
        r['fixture']['start_timestamp'] = self.KICK
        return r

    def test_partial_curve_tried_during_match_is_retried_now(self):
        # Tentativa feita aos ~60' (jogo ainda ao vivo): não esperar 12 h.
        r = self.finished(59)
        self.assertEqual(fb.retry_wait_hours(r, self.KICK + 3600, False), 0)

    def test_partial_curve_tried_after_match_waits_short(self):
        r = self.finished(59)
        self.assertEqual(fb.retry_wait_hours(r, self.KICK + 4 * 3600, False), 3)

    def test_complete_curve_keeps_long_window(self):
        r = self.finished(90)
        self.assertEqual(fb.retry_wait_hours(r, self.KICK + 3600, False), fb.RETRY_HOURS)

    def test_source_without_momentum_keeps_long_window(self):
        r = self.finished(0)
        r['momentum_diagnostic'] = {'state': 'not_provided'}
        self.assertEqual(fb.retry_wait_hours(r, self.KICK + 3600, False), fb.RETRY_HOURS)

    def test_missing_goals_rule_preserved(self):
        self.assertEqual(fb.retry_wait_hours(self.finished(90), self.KICK, True), 3)

    def test_without_kickoff_uses_short_window(self):
        r = self.finished(59)
        del r['fixture']['start_timestamp']
        self.assertEqual(fb.retry_wait_hours(r, self.KICK, False), 3)


class CompleteCurves(unittest.TestCase):
    def test_all_partial_curves_fit_even_beyond_reserve(self):
        # 19 curvas parciais (medido em 29/11) não podem ficar presas a 14 vagas.
        partial = [((1, 1, -i), 'd', 'p%d' % i) for i in range(19)]
        goals = [((0, 1, -i), 'd', 'g%d' % i) for i in range(60)]
        keys = set(k for _, _, k in partial)
        picked = fb.pick_choices(goals + partial, keys, 42, partial_keys=keys)
        self.assertEqual(sum(k.startswith('p') for _, _, k in picked), 19)
        self.assertEqual(len(picked), 42)

    def test_partial_cap_keeps_room_for_other_work(self):
        partial = [((1, 1, -i), 'd', 'p%d' % i) for i in range(80)]
        goals = [((0, 1, -i), 'd', 'g%d' % i) for i in range(60)]
        keys = set(k for _, _, k in partial)
        picked = fb.pick_choices(goals + partial, keys, 42, partial_keys=keys)
        self.assertEqual(sum(k.startswith('p') for _, _, k in picked), fb.PARTIAL_MAX)

    def test_oldest_partial_not_starved(self):
        # Ordem por recência deixava a curva mais antiga sempre fora.
        partial = [((1, 1, -i), 'd', 'p%d' % i) for i in range(19)]
        keys = set(k for _, _, k in partial)
        picked = fb.pick_choices(partial, keys, 42, partial_keys=keys)
        self.assertIn('p0', [k for _, _, k in picked])

    def test_empty_curve_in_uncovered_league_is_not_a_gap(self):
        r = row([])
        r['fixture']['league'] = 'Sem cobertura'
        self.assertFalse(fb.pressure_gap(r, {'Sem cobertura': 'uncovered'}))
        self.assertTrue(fb.pressure_gap(r, {'Sem cobertura': None}))
        self.assertTrue(fb.pressure_gap(r))

    def test_partial_curve_in_uncovered_league_still_a_gap(self):
        # Se a fonte já publicou pontos do jogo, completar sempre.
        r = row([(m, 1) for m in range(1, 41)])
        r['fixture']['league'] = 'X'
        self.assertTrue(fb.pressure_gap(r, {'X': 'uncovered'}))

    def test_empty_gaps_from_covered_leagues_first(self):
        gaps = [((1, 1, -i), 'd', 'u%d' % i) for i in range(20)] + \
               [((1, 1, 0), 'd', 'cov')]
        keys = set(k for _, _, k in gaps)
        picked = fb.pick_choices(gaps, keys, 5, covered_keys={'cov'})
        self.assertIn('cov', [k for _, _, k in picked])


class SingleRequestPerMatch(unittest.TestCase):
    def test_dedupe_keeps_best_priority_once(self):
        c = [((2, 1, 0), '2026-11-28', 'k'), ((1, 1, 0), '2026-11-29', 'k'), ((3, 1, 0), 'd', 'z')]
        out = fb.dedupe(c)
        self.assertEqual(sorted(k for _, _, k in out), ['k', 'z'])
        self.assertIn(((1, 1, 0), '2026-11-29', 'k'), out)

    def test_apply_packet_completes_curve(self):
        r = row([(m, 1) for m in range(1, 46)])
        info = {'scout_fields_added': 0, 'matches_with_stats': 0, 'events_added': 0,
                'lineups_added': 0, 'pressure_points_added': 0}
        fb.apply_packet(r, packet([(m, 3) for m in range(1, 91)]), info)
        self.assertEqual(len(r['thermometer']['points']), 90)
        self.assertEqual(info['pressure_points_added'], 45)


class ReservedSlots(unittest.TestCase):
    def test_pressure_gaps_get_reserved_slots(self):
        goals = [((0, 1, -i), 'd', 'g%d' % i) for i in range(60)]
        gaps = [((1, 1, -i), 'd', 'p%d' % i) for i in range(30)]
        picked = fb.pick_choices(goals + gaps, set(k for _, _, k in gaps), 42)
        self.assertEqual(len(picked), 42)
        self.assertGreaterEqual(sum(k.startswith('p') for _, _, k in picked), fb.PRESSURE_SLOTS)

    def test_unused_reserve_goes_back_to_others(self):
        goals = [((0, 1, -i), 'd', 'g%d' % i) for i in range(60)]
        self.assertEqual(len(fb.pick_choices(goals, set(), 42)), 42)


    def test_partial_curves_first_within_reserve(self):
        gaps = [((0, 1, -i), 'd', 'e%d' % i) for i in range(30)] + [((2, 1, 0), 'd', 'partial')]
        keys = set(k for _, _, k in gaps)
        picked = fb.pick_choices(gaps, keys, 5, partial_keys={'partial'})
        self.assertIn('partial', [k for _, _, k in picked])


if __name__ == '__main__':
    unittest.main()
