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

    def test_explicit_user_copy_and_local_shot_change(self):
        data = self.sample([('intro', dict(holder='two_people'))])
        data['lines'][0]['target'] = '用户指定的新台词。'
        data['shots'][0]['target']['objects']['prop']['start']['holder'] = 'one_person'
        data['user_edits'] = [
            dict(kind='line', id='L1', path=['text'], source=data['lines'][0]['source'],
                 target='用户指定的新台词。', request_quote='文案改成用户指定的新台词。', evidence=['frame.txt']),
            dict(kind='shot', id='S0', path=['objects', 'prop', 'start', 'holder'],
                 source='two_people', target='one_person', request_quote='锅不需要搬运的人', evidence=['frame.txt'])]
        self.assertEqual(module.check(data, self.base)[0], [])
        data['shots'][0]['target']['camera'] = 'unsolicited closeup'
        self.assertTrue(module.check(data, self.base)[0])

    def test_user_edit_requires_matching_source_and_evidence(self):
        data = self.sample([('intro', dict(cap='closed'))])
        data['user_edits'] = [dict(kind='line', id='L1', path=['text'], source='wrong source',
                                   target='replacement', request_quote='change', evidence=['frame.txt'])]
        self.assertTrue(module.check(data, self.base)[0])

    def test_user_edit_cannot_replace_object_container(self):
        data = self.sample([('dining', dict(orientation='opening_up', contents='food'))])
        old = copy.deepcopy(data['shots'][0]['source']['objects'])
        new = {'prop': {'start': dict(orientation='bottom_up', contents='empty'), 'end': dict(orientation='bottom_up', contents='empty')}}
        data['shots'][0]['target']['objects'] = new
        data['user_edits'] = [dict(kind='shot', id='S0', path=['objects'], source=old, target=new,
                                   request_quote='只改使用位置', evidence=['frame.txt'])]
        self.assertTrue(module.check(data, self.base)[0])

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

    def product_case(self):
        data = self.sample([
            ('dining', dict(orientation='opening_up', contents='food')),
            ('cleaning', dict(contact_surface='inside', orientation='opening_up', tool='blue_cloth')),
        ])
        data['shots'][1]['target']['objects']['prop']['start']['contact_surface'] = 'outside_bottom'
        data['shots'][1]['target']['objects']['prop']['start']['orientation'] = 'bottom_up'
        data['product_adaptations'] = [
            dict(id='A1', shot_id='S1', path=['objects', 'prop', 'start', 'contact_surface'],
                 source='inside', target='outside_bottom', basis='product_reference',
                 reason='Target product specifies the exterior pan bottom', evidence=['frame.txt']),
            dict(id='A2', shot_id='S1', path=['objects', 'prop', 'start', 'orientation'],
                 source='opening_up', target='bottom_up', basis='usage_dependency', depends_on='A1',
                 reason='Expose the required contact surface without changing camera', evidence=['frame.txt']),
        ]
        return data

    def test_product_use_and_necessary_orientation_change(self):
        data = self.product_case()
        errors, warnings = module.check(data, self.base)
        self.assertEqual(errors, [])
        self.assertTrue(any('manual review' in w for w in warnings))

    def test_product_exception_does_not_unlock_other_facts(self):
        data = self.product_case()
        for field in ('camera', 'framing', 'start', 'end', 'phase', 'expression', 'action'):
            changed = copy.deepcopy(data)
            changed['shots'][1]['target'][field] = 'unauthorized'
            self.assertTrue(module.check(changed, self.base)[0], field)
        for field in ('tool', 'orientation', 'contents'):
            changed = copy.deepcopy(data)
            changed['shots'][0]['target']['objects']['prop']['start'][field] = 'leaked cleaning state'
            self.assertTrue(module.check(changed, self.base)[0], field)
        changed = copy.deepcopy(data)
        changed['lines'][0]['target'] = 'New polished dialogue'
        self.assertTrue(module.check(changed, self.base)[0])

    def test_product_exception_needs_exact_evidence_and_cause(self):
        data = self.product_case()
        for field, value in [('reason', ''), ('evidence', ['missing.txt']), ('source', 'wrong'),
                             ('target', ''), ('shot_id', 'missing'), ('basis', 'rewrite')]:
            changed = copy.deepcopy(data)
            changed['product_adaptations'][0][field] = value
            self.assertTrue(module.check(changed, self.base)[0], field)
        for cause in ('missing', 'A2', ['A1'], None):
            changed = copy.deepcopy(data)
            changed['product_adaptations'][1]['depends_on'] = cause
            self.assertTrue(module.check(changed, self.base)[0])

    def test_product_exception_cannot_whitelist_camera_or_whole_objects(self):
        data = self.product_case()
        for path in (['camera'], ['objects'], ['objects', 'prop', 'start', 'tool'],
                     ['objects', '*', 'start', 'contact_surface'], ['action']):
            changed = copy.deepcopy(data)
            changed['product_adaptations'][0]['path'] = path
            self.assertTrue(module.check(changed, self.base)[0], path)
        changed = copy.deepcopy(data)
        changed['product_adaptations'].append(copy.deepcopy(changed['product_adaptations'][0]))
        self.assertTrue(module.check(changed, self.base)[0])
        changed['product_adaptations'][-1]['id'] = 'A3'
        self.assertTrue(module.check(changed, self.base)[0])

    def test_product_exception_is_not_implicit_and_must_be_applied(self):
        data = self.product_case()
        data.pop('product_adaptations')
        self.assertTrue(module.check(data, self.base)[0])
        data = self.product_case()
        data['shots'][1]['target'] = copy.deepcopy(data['shots'][1]['source'])
        self.assertTrue(module.check(data, self.base)[0])
        data = self.product_case()
        data['product_adaptations'][1]['shot_id'] = 'S0'
        self.assertTrue(module.check(data, self.base)[0])

    def test_product_use_across_domains_without_scene_rewrites(self):
        for field, before, after in [('contact_surface', 'inside', 'outside_bottom'),
                                     ('contact_surface', 'fabric', 'leather'),
                                     ('application_site', 'skin', 'hair'),
                                     ('application_site', 'wrist', 'ankle'),
                                     ('application_site', 'tabletop', 'car_air_vent'),
                                     ('dispensing_method', 'aerosol', 'squeeze_nozzle')]:
            with self.subTest(field=field):
                data = self.sample([('use', {field: before})])
                data['shots'][0]['target']['objects']['prop']['end'][field] = after
                data['product_adaptations'] = [dict(
                    id='A1', shot_id='S0', path=['objects', 'prop', 'end', field],
                    source=before, target=after, basis='product_reference', reason='Visible product use',
                    evidence=['frame.txt'])]
                self.assertEqual(module.check(data, self.base)[0], [])
        for invalid in (None, {}, [None], [{'id': [], 'path': []}]):
            data = self.product_case()
            data['product_adaptations'] = invalid
            self.assertTrue(module.check(data, self.base)[0])


if __name__ == '__main__':
    unittest.main()
