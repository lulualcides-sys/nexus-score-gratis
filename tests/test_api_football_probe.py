"""Diagnóstico da API-Football: mostra o motivo da falha sem vazar chave ou conta."""
import io
import json
import unittest

import api_football_probe as probe

KEY = 'abc123SECRETKEY'


class ProbeTest(unittest.TestCase):
    def test_reports_source_error_and_redacts_key(self):
        def fetcher(url, key):
            return {'errors': {'token': 'Invalid key ' + key}, 'response': []}
        out = probe.run(KEY, fetcher, today='2026-12-24')
        text = json.dumps(out)
        self.assertNotIn(KEY, text)
        self.assertIn('Invalid key', text)
        self.assertEqual(out['status']['ok'], False)

    def test_never_exposes_account_data(self):
        def fetcher(url, key):
            if url.endswith('/status'):
                return {'errors': [], 'response': {
                    'account': {'firstname': 'Ana', 'email': 'ana@example.com'},
                    'subscription': {'plan': 'Free', 'active': True},
                    'requests': {'current': 3, 'limit_day': 100}}}
            return {'errors': [], 'response': [{'x': 1}, {'x': 2}]}
        out = probe.run(KEY, fetcher, today='2026-12-24')
        text = json.dumps(out)
        self.assertNotIn('ana@example.com', text)
        self.assertNotIn('Ana', text)
        self.assertEqual(out['status']['plan'], 'Free')
        self.assertEqual(out['status']['limit_day'], 100)
        self.assertEqual(out['fixtures_today']['items'], 2)
        self.assertEqual(out['injuries_today']['items'], 2)

    def test_missing_key_makes_no_request(self):
        def fetcher(url, key):
            raise AssertionError('não deveria consultar')
        self.assertEqual(probe.run('', fetcher, today='2026-12-24'), {'key': 'missing_secret'})

    def test_two_keys_in_one_secret_are_checked_separately_without_leaking(self):
        def fetcher(url, key):
            self.assertTrue(url.endswith('/status'))
            if key == 'OTHERKEY999':
                return {'errors': {'token': 'Error/Missing application key.'}, 'response': []}
            return {'errors': [], 'response': {'subscription': {'plan': 'Free', 'active': True}}}
        out = probe.run('OTHERKEY999\n' + KEY, fetcher, today='2026-12-24')
        text = json.dumps(out)
        self.assertNotIn(KEY, text)
        self.assertNotIn('OTHERKEY999', text)
        self.assertEqual(out['key'], 'bad_format')
        self.assertEqual([row['ok'] for row in out['checks']], [False, True])

    def test_http_failure_is_reported_by_type_only(self):
        def fetcher(url, key):
            raise OSError('boom ' + key)
        out = probe.run(KEY, fetcher, today='2026-12-24')
        self.assertNotIn(KEY, json.dumps(out))
        self.assertEqual(out['status']['error'], 'OSError')


if __name__ == '__main__':
    unittest.main()
