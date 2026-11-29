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
