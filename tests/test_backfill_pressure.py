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


if __name__ == '__main__':
    unittest.main()
