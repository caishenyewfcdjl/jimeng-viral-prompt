import copy
import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('check_fidelity', Path(__file__).resolve().parents[1] / 'scripts/check_fidelity.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class FidelityTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        (self.base / 'frame.txt').write_text('synthetic evidence, not real media')

    def sample(self, phases):
        shots = []
        for i, (phase, states) in enumerate(phases):
            source = dict(start=i*2, end=(i+1)*2, phase=phase, framing='medium', camera='static',
                          action='observed action', expression='observed reaction',
                          objects={'prop': {'start': states, 'end': copy.deepcopy(states)}})
            shots.append(dict(id=f'S{i}', source=source, target=copy.deepcopy(source),
                              line_ids=['L1'] if i == 0 else [], evidence=['frame.txt']))
        return dict(brand_replacements=[dict(source='旧牌', target='新牌')], on_screen_text='forbidden',
                    lines=[dict(id='L1', source='这个旧牌，不仅不伤手。', target='这个新牌，不仅不伤手。',
                                delivery='speech', evidence_status='subtitle_only', evidence=['frame.txt'])], shots=shots)

    def test_phase_isolation_across_domains(self):
        # Each later state is valid locally, but must never replace the opening state.
        scenarios = [
            [('dining', dict(orientation='opening_up', contents='food')), ('cleaning', dict(orientation='bottom_up', contents='empty'))],
            [('intro', dict(cap='closed', holder='left')), ('application', dict(cap='open', holder='right'))],
            [('preparation', dict(material='uninstalled', surface='wet')), ('result', dict(material='installed', surface='dry'))],
            [('arrival', dict(person='seated', expression='calm')), ('reaction', dict(person='standing', expression='surprised'))],
        ]
        for phases in scenarios:
            with self.subTest(phases=phases):
                data = self.sample(phases)
                self.assertEqual(module.check(data, self.base)[0], [])
                data['shots'][0]['target']['objects'] = copy.deepcopy(data['shots'][1]['source']['objects'])
                self.assertTrue(module.check(data, self.base)[0])

    def test_no_polishing_even_claims_and_grammar(self):
        data = self.sample([('intro', dict(cap='closed'))])
        for text in ('这个新牌，不伤材质。', '这个新牌，不仅不伤手！', '这个新牌真好用。'):
            changed = copy.deepcopy(data)
            changed['lines'][0]['target'] = text
            self.assertTrue(module.check(changed, self.base)[0])

    def test_no_onscreen_words_and_no_deleted_voice(self):
        data = self.sample([('intro', dict(cap='closed'))])
        for mutate in ('screen', 'delivery', 'delete'):
            changed = copy.deepcopy(data)
            if mutate == 'screen': changed['on_screen_text'] = 'subtitles'
            if mutate == 'delivery': changed['lines'][0]['delivery'] = 'subtitle'
            if mutate == 'delete': changed['shots'][0]['line_ids'] = []
            self.assertTrue(module.check(changed, self.base)[0])

    def test_missing_evidence_and_unavailable_words(self):
        data = self.sample([('intro', dict(cap='closed'))])
        self.assertTrue(module.check(data, self.base)[1])
        data['lines'][0]['evidence_status'] = 'unavailable'
        self.assertTrue(module.check(data, self.base)[0])
        data['lines'][0]['evidence_status'] = 'audio_verified'
        data['shots'][0]['evidence'] = ['missing.jpg']
        self.assertTrue(module.check(data, self.base)[0])

    def test_camera_expression_timing_and_tools_preserved(self):
        data = self.sample([('intro', dict(tool='squeegee'))])
        for field in ('camera', 'expression', 'start', 'framing', 'action'):
            changed = copy.deepcopy(data)
            changed['shots'][0]['target'][field] = 'changed'
            self.assertTrue(module.check(changed, self.base)[0], field)

    def test_brand_mapping_is_literal_and_not_cascading(self):
        data = self.sample([('intro', dict(cap='closed'))])
        data['brand_replacements'] = [dict(source='A+', target='B'), dict(source='B', target='C')]
        data['lines'][0].update(source='A+ B', target='B C')
        self.assertFalse(module.check(data, self.base)[0])

    def test_silent_video_and_cross_shot_line(self):
        data = self.sample([('intro', dict(cap='closed')), ('next', dict(cap='open'))])
        data['shots'][1]['line_ids'] = ['L1']
        self.assertFalse(module.check(data, self.base)[0])
        data['lines'] = []
        for shot in data['shots']: shot['line_ids'] = []
        self.assertFalse(module.check(data, self.base)[0])

    def test_malformed_input_returns_errors(self):
        for data in ([], {}, {'brand_replacements': [None], 'shots': [None], 'lines': [None]}):
            self.assertTrue(module.check(data, self.base)[0])


if __name__ == '__main__':
    unittest.main()
