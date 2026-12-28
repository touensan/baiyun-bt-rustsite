import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import manager as m


class LinkedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        file = root / 'linked-services.json'
        file.write_text(json.dumps({'demo': {'port': 0, 'entry': '/opt/demo'}}))
        file.chmod(0o600)
        self.manager = m.Manager(Mock(), root)
        self.params = dict(domain='demo', kind='project', revision='v', unit='other.service')
        mock = patch.object(m.LinkedService, 'snapshot', return_value=(
            dict(ActiveState='active', MainPID='123'), True, 'v'))
        self.snap = mock.start()
        self.addCleanup(mock.stop)

    def call(self, op):
        return self.manager.dispatch(dict(self.params, op=op))

    @patch.object(m, 'run')
    def test_allowed(self, run):
        self.assertEqual(self.call('overview')['sites'][0]['unit'], 'demo.service')
        self.assertTrue(self.call('probe')['healthy'])
        self.call('restart')
        run.assert_called_once_with('systemctl', 'restart', 'demo.service', timeout=30)
        self.snap.side_effect = [(dict(ActiveState=v), True, 'v') for v in ('active','inactive')]
        self.call('stop')
        self.snap.side_effect = [(dict(ActiveState=v, MainPID='52'), True, 'v') for v in ('inactive','active')]
        self.call('start')
        self.assertEqual([x.args[1] for x in run.call_args_list], ['restart','stop','start'])

    @patch.object(m, 'run')
    def test_reject(self, run):
        for op in ('settings','publish','create','detach','rollback','restore','recover','bind'):
            with self.assertRaises(m.Problem):
                self.call(op)
        self.params['revision'] = 'old'
        with self.assertRaises(m.Problem):
            self.call('restart')
        self.snap.return_value = ({}, False, 'old')
        with self.assertRaises(m.Problem):
            self.call('logs')
        run.assert_not_called()
