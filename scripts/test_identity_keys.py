"""python -m unittest scripts/test_identity_keys.py"""
import base64
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import identity_keys


class Keyring(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(); self.addCleanup(directory.cleanup)
        previous = identity_keys.PATH; self.addCleanup(setattr, identity_keys, 'PATH', previous)
        identity_keys.PATH = Path(directory.name) / 'identity_keyring'

    def ring(self):
        import json
        return json.loads(identity_keys.PATH.read_text())

    def test_created_once_with_independent_keys(self):
        identity_keys.ensure(); first = self.ring(); identity_keys.ensure()
        self.assertEqual(first, self.ring())
        self.assertNotEqual(first['wrapping']['keys']['1'], first['fingerprint']['keys']['1'])
        self.assertEqual(32, len(base64.b64decode(first['wrapping']['keys']['1'])))
        self.assertEqual({'private', 'public'}, set(first['signing']['keys']['1']))

    def test_rotation_keeps_the_old_version_until_it_is_retired(self):
        identity_keys.ensure(); ring = self.ring(); old = ring['signing']['keys']['1']
        self.assertEqual(2, identity_keys.rotate(ring, 'signing'))
        self.assertEqual((2, old), (ring['signing']['active'], ring['signing']['keys']['1']))
        with self.assertRaises(SystemExit): identity_keys.retire(ring, 'signing', 2)
        identity_keys.retire(ring, 'signing', 1)
        self.assertEqual(['2'], list(ring['signing']['keys']))

    def test_handing_over_keeps_what_reads_and_checks_and_nothing_that_signs(self):
        identity_keys.ensure(); identity_keys.hand_over(self.ring())
        text = identity_keys.PATH.with_name('identity_keyring_before').read_text()
        self.assertNotIn('private', text); self.assertNotIn(self.ring()['signing']['keys']['1']['private'], text)
        import json
        self.assertEqual(self.ring()['wrapping'], json.loads(text)['wrapping']); self.assertEqual(self.ring()['fingerprint'], json.loads(text)['fingerprint'])


if __name__ == '__main__': unittest.main()
