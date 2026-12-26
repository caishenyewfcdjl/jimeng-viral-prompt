import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave

from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
try:
    import segment_review as review
finally:
    sys.path.pop(0)


def plan():
    return dict(duration=1, setup='竖屏，演员对镜说话。', authoritative_copy='是我。',
                shots=[dict(id='a', start=0, end=1, visual='演员抬头。', camera='连续缓推。')],
                lines=[dict(id='l', start=.1, end=.9, speaker='演员', text='是我。', delivery='喜出望外',
                            audio_status='asr_unverified', visibility={'a': '画内'})])


class SegmentReview(unittest.TestCase):
    def test_join_uses_preceding_frame_and_flags_crossing_at_adjusted_time(self):
        times = [0, .04, .07, .12, .23, .25, .74]
        lines = plan()['lines']
        joined, index = review.handoff_at(times, .25, [], lines)
        self.assertEqual(index, 4)
        self.assertEqual(joined['crossing_lines'], ['l'])
        joined, index = review.handoff_at(times, 1, [dict(start=.74, end=1)], lines)
        self.assertEqual(index, 5)
        self.assertEqual(joined['cut_at'], .74)
        self.assertEqual(joined['crossing_lines'], ['l'])
        joined, index = review.handoff_at(times, .1, [dict(start=0, end=.12)], lines)
        self.assertEqual(index, -1)
        self.assertIsNone(joined['frame'])
        self.assertFalse(joined['crossing_lines'])

    def test_visible_only_including_short_and_missing_intervals(self):
        sample = plan()
        sample['shots'] = [dict(id='a', start=0, end=.27), dict(id='b', start=.27, end=.72),
                           dict(id='c', start=.72, end=1)]
        sample['lines'][0]['visibility'] = {'a': '画内', 'b': '画外', 'c': '画内'}
        windows = review.speaking_windows(sample, [0, .1, .13, .26, .27, .5, .7, .9])
        self.assertEqual([w['shot_id'] for w in windows], ['a', 'c'])
        self.assertEqual(windows[0]['indexes'], [1, 2, 3])
        self.assertEqual(windows[1]['indexes'], [])
        self.assertEqual(windows[1]['end'], .9)

    def test_extra_cut_in_push_cannot_hide_behind_planned_cut(self):
        shots = [dict(start=0), dict(start=2), dict(start=4)]
        self.assertEqual(review.compare_cuts([1.99, 2.03, 3.2], shots, .1), ([2.03, 3.2], [4]))


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires FFmpeg and ffprobe')
class SegmentReviewIntegration(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.video = self.root / 'sample.mkv'
        self.plan = self.root / 'plan.json'
        self.plan.write_text(json.dumps(plan()), encoding='utf-8')

    def make_video(self, black):
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=white:s=64x96:d=1:r=10',
                        '-vf', f"drawbox=color=black:t=fill:enable='gte(t,{black})',setpts=PTS+2/TB",
                        '-c:v', 'ffv1', str(self.video)], capture_output=True, check=True, timeout=30)

    def test_black_tail_on_nonzero_source_pts(self):
        self.make_video(.7)
        folder = self.root / 'check'
        report = review.review(self.video, self.plan, folder)
        self.assertEqual(report['status'], 'pending_visual_and_audio_review')
        self.assertEqual(report['black_ranges'], [dict(start=.7, end=1, line_ids=['l'])])
        self.assertEqual(report['unexpected_cuts'], [.7])
        self.assertEqual(report['cut_pairs'][0]['indexes'], [6, 7])
        self.assertEqual(report['handoff']['crossing_lines'], ['l'])
        frame = report['handoff']['frame']
        self.assertEqual((frame['source_frame_index'], frame['time'], frame['source_pts_time']), (6, .6, 2.6))
        image = folder / frame['file']
        self.assertEqual(hashlib.sha256(image.read_bytes()).hexdigest(), frame['sha256'])
        with Image.open(image) as picture:
            self.assertEqual(picture.size, (64, 96))
            self.assertGreater(picture.convert('L').getpixel((10, 10)), 200)
        self.assertTrue((folder / report['lip_windows'][0]['sheet']).is_file())
        self.assertIn('口型', (folder / 'review.md').read_text(encoding='utf-8'))
        with self.assertRaises(FileExistsError):
            review.review(self.video, self.plan, folder)

    def test_cli_mid_segment(self):
        self.make_video(.9)
        folder = self.root / 'mid'
        result = subprocess.run([sys.executable, str(SCRIPTS / 'segment_review.py'), '--video', str(self.video),
                                 '--plan', str(self.plan), '--join-at', '0.5', '--output', str(folder)],
                                capture_output=True, text=True, timeout=45)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['cut_at'], .5)
        report = json.loads((folder / 'review.json').read_text(encoding='utf-8'))
        self.assertEqual(report['handoff']['frame']['time'], .4)
        self.assertEqual(report['black_ranges'][0]['line_ids'], [])
        with self.assertRaisesRegex(ValueError, 'join-at'):
            review.review(self.video, self.plan, self.root / 'invalid', join_at=1.1)

    def test_all_black_has_no_handoff(self):
        self.make_video(0)
        folder = self.root / 'dark'
        report = review.review(self.video, self.plan, folder)
        self.assertEqual(report['handoff']['cut_at'], 0)
        self.assertIsNone(report['handoff']['frame'])
        self.assertFalse((folder / 'handoff.png').exists())

    def test_compare_visual_edges_and_consecutive_audio_with_real_files(self):
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=white:s=64x96:d=1:r=10',
                        '-f', 'lavfi', '-i', 'sine=frequency=800:sample_rate=24000:duration=1',
                        '-c:v', 'ffv1', '-c:a', 'pcm_s16le', str(self.video)],
                       capture_output=True, check=True, timeout=30)
        sample = plan()
        sample['shots'][0]['visual'] += '(0.5–0.5s) 接触与现场声同步'
        self.plan.write_text(json.dumps(sample), encoding='utf-8')
        a, b = self.root/'first', self.root/'second'
        review.review(self.video, self.plan, a, join_at=.5)
        report = review.review(self.video, self.plan, b, previous_review=a/'review.json')
        self.assertEqual(report['seam']['crossing_lines'], ['l'])
        cue = report['contact_windows'][0]
        self.assertEqual(cue['indexes'], [3, 4, 5, 6, 7])
        self.assertTrue((b/cue['sheet']).is_file())
        with wave.open(str(b/cue['sound_file']), 'rb') as clip:
            self.assertEqual(clip.getnframes(), 12000)
        with Image.open(b/'join.jpg') as image:
            self.assertEqual(image.width, 512)
        with wave.open(str(b/'join.wav'), 'rb') as sound:
            self.assertEqual(sound.getnframes(), 36000)
            self.assertGreater(len(set(sound.readframes(12000))), 10)
            self.assertGreater(len(set(sound.readframes(24000))), 10)


if __name__ == '__main__':
    unittest.main()
