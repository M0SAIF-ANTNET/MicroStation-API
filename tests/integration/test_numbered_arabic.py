"""The exact 29-item synthetic drawing must never reach a model."""
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from tests._support import make_manager

PROMPT = (Path(__file__).parent.parent / 'fixtures' / 'substation-numbered-ar.txt').read_text(encoding='utf-8')


class NoModel:
    name = 'ollama'

    def plan(self, *args, **kwargs):
        raise AssertionError('numbered prompts must not reach the model')


class NumberedArabicTest(unittest.TestCase):
    def test_exact_sheet(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = make_manager(Path(directory), planner=NoModel())
            status = manager.submit(dict(prompt=PROMPT, units='mm', backend='svg', planner='ollama'))
            self.assertEqual(status['state'], 'succeeded', status.get('error'))
            self.assertEqual(status['spec_summary']['planner'], 'requirement_executor')
            self.assertEqual(status['coverage']['counts']['verified'], 29)
            spec = json.loads((manager.jobs_root / status['job_id'] / 'spec.json').read_text())
            self.assertEqual((spec['sheet']['width'], spec['sheet']['height']), (841, 594))
            ops = spec['operations']
            self.assertEqual(Counter(row['op'] for row in ops), dict(rectangle=12, text=25, line=22, circle=9))
            self.assertEqual({row['radius'] for row in ops if row['op']=='circle' and row['cx']==300}, {20, 30})
            self.assertEqual([row['height'] for row in ops if row.get('value') in {'F1','F2','F3','F4','F5'}], [4]*5)
            self.assertTrue(any(row.get('value') == '3. REV C - ADDED FEEDER F5' for row in ops))
            self.assertTrue(any(row.get('value') == '841' and row['x']==400 and row['y']==35 for row in ops))

    def test_structural_leftover_is_named(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = make_manager(Path(directory), planner=NoModel())
            status = manager.submit(dict(prompt='1) مستطيل 20x35 في (0,0) وقوس عند (5,6)',
                                         units='mm', backend='svg', planner='ollama'))
            self.assertEqual(status['state'], 'failed')
            self.assertIn('#1:', status['error'])
            self.assertIn('No model was called', status['error'])
