"""A disposable snapshot is optional. Its source checks are mandatory."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import navigation_cache as nav


class NavigationSnapshotTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / 'record.json'
        self.source.write_bytes(b'initial')

    def get(self, loader):
        return nav.cached(self.root, 'activity', 'v1', lambda: [self.source], loader)

    def test_failed_containment_on_first_write_does_not_lose_verified_read(self):
        load = Mock(side_effect=[{'revision': 1}, {'revision': 2}])
        with patch('foundation.owned', side_effect=ValueError('path rejected')) as guard:
            self.assertEqual(self.get(load), {'revision': 1})
            guard.assert_called_once()
        self.assertFalse(list(self.root.rglob('view-*.json')))
        self.assertEqual(self.get(load), {'revision': 2})
        self.assertEqual(self.get(load), {'revision': 2})
        self.assertEqual(load.call_count, 2)

    def test_refuse_cached_read_outside_workspace(self):
        self.assertEqual(self.get(lambda: 'old'), 'old')
        with patch.object(nav, 'owned', side_effect=ValueError('untrusted cache')), \
             patch('foundation.owned', side_effect=ValueError('untrusted cache')), \
             patch.object(nav, 'read_json') as read:
            self.assertEqual(self.get(lambda: 'checked from source'), 'checked from source')
            read.assert_not_called()

    def test_unwritable_cache_does_not_hide_source_errors(self):
        with patch.object(nav, 'write_json', side_effect=PermissionError('read only')) as write:
            self.assertEqual(self.get(lambda: 'verified'), 'verified')
            with self.assertRaisesRegex(ValueError, 'invalid source'):
                self.get(Mock(side_effect=ValueError('invalid source')))
            write.assert_called_once()

    def test_invalidated_source_is_read_again(self):
        self.assertEqual(self.get(lambda: 1), 1)
        self.source.write_bytes(b'changed source')
        self.assertEqual(self.get(lambda: 2), 2)

    def test_change_during_read_is_rejected_before_cache_write(self):
        def change():
            self.source.write_bytes(b'changed during read')
            return 'stale'
        with patch.object(nav, 'write_json') as write:
            with self.assertRaisesRegex(ValueError, '查看期间记录有更新'):
                self.get(change)
            write.assert_not_called()


if __name__ == '__main__':
    unittest.main()
