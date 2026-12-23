"""HTTP contract for reconnecting to preparations and distinguishing submission from startup."""
import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from foundation import ROOT, digest, read_json, write_json
from server import make_server


class AgentContractTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        shutil.copyfile(ROOT / 'config.example.json', self.root / 'config.json')
        (self.root / 'VERSION').write_text('test', encoding='utf8')

    def start(self, workers=False):
        server = make_server(self.root, port=0, start_workers=workers)
        self.addCleanup(server.server_close)
        if server.disk_observer:
            self.addCleanup(server.disk_observer.stop)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        self.url = f'http://127.0.0.1:{server.server_port}'
        self.token = read_json(self.root / 'data/session-token.json')['token']

    def call(self, route, body=None, token=None):
        request = Request(self.url + '/api/' + route,
                          data=None if body is None else json.dumps(body).encode(),
                          headers={'Content-Type': 'application/json',
                                   'X-Workbench-Token': self.token if token is None else token})
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def test_health_token_and_changed_result(self):
        self.start()
        status, health = self.call('health')
        self.assertEqual((status, health['api_version'], health['execution_enabled']), (200, 1, False))
        status, error = self.call('comparison-map-preview', {}, token='expired')
        self.assertEqual((status, error), (403, dict(error='请从本工作区页面提交。',
                                                     error_code='token_invalid', retryable=True)))
        _, bootstrap = self.call('bootstrap')
        request = dict(id='pair', left_source='a', right_source='b', mode='controlled',
                       expected_dataset_sha256='previous')
        with patch('server.RecentComparisons.get', return_value={'summary': {'dataset_sha256': 'new'}}):
            status, error = self.call('comparison-map-preview', request, token=bootstrap['token'])
        self.assertEqual((status, error['error_code'], error['retryable']), (409, 'result_changed', True))
        self.assertIn('重新读取配对结果', error['error'])

    def test_missing_parameters_records_and_bundles_are_distinct(self):
        self.start()
        bundle = 'inputs_' + 'a' * 32
        folder = self.root / 'data/model-inputs' / bundle
        for route, body, status, code in [
            ('execution/prepare', {}, 400, 'missing_parameter'),
            ('execution/prepare', {'bundle_id': 'bad'}, 400, 'invalid_request'),
            ('execution/prepare', {'bundle_id': bundle}, 404, 'resource_not_found'),
            ('input-inspection/' + bundle, None, 404, 'resource_not_found'),
            ('capabilities', {}, 400, 'missing_parameter'),
            ('capabilities', {'id': 'missing', 'revision': 1}, 404, 'resource_not_found'),
        ]:
            with self.subTest(route=route, body=body):
                actual, error = self.call(route, body)
                self.assertEqual((actual, error['error_code'], error['retryable']), (status, code, False))
        self.assertFalse(folder.exists())
        folder.mkdir(parents=True)
        for manifest, record in [(None, None), ('{}', None), (None, '{}'), ('{}', '{}'), ('{', '{}')]:
            for name, contents in [('manifest.json', manifest), ('record.json', record)]:
                path = folder / name
                if contents is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_text(contents, encoding='utf8')
            for route, body in [('execution/prepare', {'bundle_id': bundle}), ('input-inspection/' + bundle, None)]:
                with self.subTest(manifest=manifest, record=record, route=route):
                    status, error = self.call(route, body)
                    self.assertEqual((status, error['error_code'], error['retryable']),
                                     (409, 'input_bundle_invalid', False))

    def test_source_and_draft_revisions_round_trip_for_jobs_and_wall_checks(self):
        from manage import current
        from record_store import Store
        from workspace_setup import initialize
        initialize(self.root)
        catalog = current(self.root)
        records = [dict(id='source-a', revision='source_ab12'), dict(id='source-b', revision='002'),
                   dict(id='draft-a', revision=2)]
        catalog['records'].update({r['id']: r for r in records[:2]})
        with Store(catalog, self.root).connect() as db:
            draft = records[-1]
            db.execute('INSERT INTO versions VALUES(?,?,?,?)',
                       (draft['id'], draft['revision'], json.dumps(draft), 'test'))
        for i, record in enumerate(records, 1):
            job_id = 'job_' + f'{i:032x}'
            job = dict(id=job_id, record_id=record['id'], revision=record['revision'], kind='generate',
                       state='ready', started_epoch=1, finished_epoch=2, result={'id': 'test'})
            write_json(self.root / 'data/input-preparations' / (job_id + '.json'), job, self.root)
        with patch('server.current', return_value=catalog):
            self.start()
        for i, record in enumerate(records, 1):
            ident, revision = record['id'], record['revision']
            with self.subTest(ident=ident, revision=revision):
                status, saved = self.call(f'records/{ident}?revision={revision}')
                self.assertEqual((status, saved['revision']), (200, revision))
                status, latest = self.call(f'input-preparations/latest?id={ident}&revision={revision}')
                self.assertEqual((status, latest['id'], latest['revision']), (200, 'job_' + f'{i:032x}', revision))
                bundle = 'inputs_' + f'{i:032x}'
                folder = self.root / 'data/model-inputs' / bundle
                manifest = dict(id=bundle, record_id=ident, revision=revision, identity={'record': digest(record)},
                                cases=[dict(city='Fixture')])
                write_json(folder / 'manifest.json', manifest, self.root)
                write_json(folder / 'record.json', record, self.root)
                status, output = self.call(f'input-inspection/{bundle}/wall-model?record={ident}&revision={revision}')
                self.assertEqual((status, output['cases'][0]['city']), (200, 'Fixture'))
                status, error = self.call('input-preparations', dict(record, kind='invalid'))
                self.assertEqual((status, error['error_code']), (400, 'invalid_request'))
        for route, body, expected in [
            ('records/source-a?revision=3', None, (409, 'version_conflict')),
            ('capabilities', {'id': 'source-a', 'revision': 3}, (409, 'version_conflict')),
            ('records/draft-a?revision=3', None, (404, 'resource_not_found')),
            ('capabilities', {'id': 'draft-a', 'revision': 3}, (404, 'resource_not_found')),
        ]:
            status, error = self.call(route, body)
            self.assertEqual((status, error['error_code']), expected)

    def test_busy_links_to_actual_job_and_exact_duplicate_reuses_it(self):
        self.start()
        release = threading.Event()
        def generate(*args, **kwargs):
            if not release.wait(8):
                raise RuntimeError('test timeout')
            return {'id': 'fixture-input'}
        def record(ident, revision):
            return dict(id=ident, revision=revision, name=ident, factors={
                'scope': {'site_ids': ['fixture']}, 'condition': {'operation': {'mode': 'controlled'}}})
        request = dict(id='example', revision=1, kind='generate')
        with patch('server.Store.get', side_effect=record), patch('input_pipeline.build_bundle', side_effect=generate):
            try:
                status, job = self.call('input-preparations', request)
                self.assertEqual(status, 202)
                self.assertIn(job['state'], ('queued', 'running'))
                ident = job['id']
                status, duplicate = self.call('input-preparations', request)
                self.assertEqual((status, duplicate['id']), (202, ident))
                for changed in (dict(request, output_contract='hourly'), dict(request, id='other')):
                    status, error = self.call('input-preparations', changed)
                    self.assertEqual((status, error['error_code'], error['retryable'], error['active_job_id']),
                                     (400, 'preparation_busy', True, ident))
                status, latest = self.call('input-preparations/latest?id=example&revision=1&prefer_active=1')
                self.assertEqual((status, latest['id']), (200, ident))
            finally:
                release.set()
            deadline = time.monotonic() + 5
            while True:
                _, done = self.call('input-preparations/' + ident)
                if done['state'] == 'ready' or time.monotonic() >= deadline:
                    break
                time.sleep(.05)
            self.assertEqual((done['state'], done['result']['id']), ('ready', 'fixture-input'))

    def test_restart_marks_old_job_interrupted(self):
        ident = 'job_' + 'b' * 32
        folder = self.root / 'data/input-preparations'
        folder.mkdir(parents=True)
        job = dict(id=ident, record_id='example', revision=1, kind='generate', state='running',
                   stage='fixture', started_epoch=1, updated_epoch=2)
        (folder / (ident + '.json')).write_text(json.dumps(job), encoding='utf8')
        self.start()
        status, result = self.call('input-preparations/latest?id=example&revision=1&kind=generate')
        self.assertEqual((status, result['id'], result['state']), (200, ident, 'interrupted'))
        self.assertIn('服务已重启', result['error'])

    def assert_registered_once(self, workers, code):
        self.start(workers)
        request = dict(review_id='fixture-review', plan_sha256='fixture-hash')
        plan = {'case_count': 1, 'cases': [dict(index=0, identity='fixture', mode='controlled')]}
        with patch('execution_queue.load_review', return_value=plan), patch('server.ensure_worker',
                   return_value={'ready': False, 'error': '后台未就绪'}) as worker:
            status, first = self.call('execution/submit', request)
            self.assertEqual(status, 201)
            self.assertFalse(first['reused_submission'])
            self.assertEqual((first['startup']['ready'], first['startup']['error_code'],
                              first['startup']['retryable']), (False, code, workers))
            status, second = self.call('execution/submit', request)
            self.assertEqual((status, second['id'], second['reused_submission']), (201, first['id'], True))
            self.assertEqual(worker.call_count, int(workers))
            if workers:
                self.assertNotIn('startup', second)
                status, err = self.call('execution/control', dict(id=first['id'], action='resume'))
                self.assertEqual((status, err['error_code'], err['retryable']), (503, code, True))

    def test_preview_returns_registered_batch(self):
        self.assert_registered_once(False, 'execution_disabled')

    def test_worker_failure_keeps_receipt_and_control_reports_unavailable(self):
        self.assert_registered_once(True, 'startup_unavailable')


if __name__ == '__main__':
    unittest.main()
