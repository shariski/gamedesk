import datetime as dt
import hashlib
import json
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import recording
import recording_merge
from test_session_upload import UploadFixture


class GroupingTests(unittest.TestCase):
    def test_eligible_skips_uploaded_pending_merged_and_held(self):
        ok = {'phase': 'waiting_upload_limit', 'created': '2026-12-11T21:00:00+07:00'}
        for job in [dict(ok, phase='uploaded'), dict(ok, phase='merged'),
                    dict(ok, phase='skipped_invalid'), dict(ok, video_id='abc'),
                    dict(ok, merged_into='x'), dict(ok, hold_upload=True), dict(ok, kind='merge')]:
            self.assertFalse(recording_merge.eligible(job), job)
        self.assertTrue(recording_merge.eligible(ok))
        self.assertTrue(recording_merge.eligible(dict(ok, phase='pending_merge')))

    def test_group_key_prefers_session_and_falls_back_to_date(self):
        self.assertEqual(recording_merge.group_key({'net_session': '20261211-202128-fe86e5'}),
                         'session:20261211-202128-fe86e5')
        self.assertEqual(recording_merge.group_key({'created': '2026-12-11T23:40:00+07:00'}),
                         'day:2026-12-11')

    def test_due_ended_session_waits_for_note_grace(self):
        finished = datetime.fromisoformat('2026-12-11T21:00:00+07:00').timestamp()
        group = {'ended_at': finished + 60, 'members': [{'created': '2026-12-11T21:00:00+07:00'}]}
        self.assertFalse(recording_merge.due(group, now=finished + 120))
        self.assertTrue(recording_merge.due(group, now=finished + 901))

    def test_due_open_session_releases_after_idle_hour(self):
        group = {'ended_at': None, 'members': [{'created': '2026-12-11T21:00:00+07:00'}]}
        finished = datetime.fromisoformat(group['members'][0]['created']).timestamp()
        self.assertFalse(recording_merge.due(group, now=finished + 3599))
        self.assertTrue(recording_merge.due(group, now=finished + 3601))

    def test_group_jobs_reads_session_summary_and_orders_members(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        folder = Path(root) / '20261211-202128-fe86e5'
        folder.mkdir()
        (folder / 'summary.json').write_text(json.dumps(
            {'started_at': 1000.0, 'ended_at': 2000.0, 'activities': []}))
        jobs = [{'net_session': '20261211-202128-fe86e5', 'phase': 'queued',
                 'created': '2026-12-11T21:30:00+07:00'},
                {'net_session': '20261211-202128-fe86e5', 'phase': 'queued',
                 'created': '2026-12-11T20:00:00+07:00'}]
        [group] = recording_merge.group_jobs(jobs, root=Path(root))
        self.assertEqual([job['created'] for job in group['members']],
                         ['2026-12-11T20:00:00+07:00', '2026-12-11T21:30:00+07:00'])
        self.assertEqual((group['started_at'], group['ended_at']), (1000.0, 2000.0))
        self.assertEqual(recording_merge.label({'key': 'session:x', 'started_at': 1797007200.0,
                                                'members': []}), 'Sesi 11 Des 2026 23:40')
        legacy = {'key': 'day:2026-12-09', 'members': [{'created': '2026-12-09T23:50:00+07:00'}]}
        self.assertEqual(recording_merge.label(legacy), '09 Des 2026')


class ChapterTests(unittest.TestCase):
    def test_offsets_are_cumulative_and_reach_over_an_hour(self):
        members = [{'duration': 1097.0, 'note': 'vs Budi 2-1'},
                   {'duration': 1013.0, 'note': 'vs Andi 1-3'}]
        self.assertEqual(recording_merge.chapter_lines(members),
                         ['00:00 vs Budi 2-1', '18:17 vs Andi 1-3'])

    def test_missing_note_falls_back_to_clock_time(self):
        members = [{'duration': 60.0, 'created': '2026-12-11T21:08:00+07:00'}]
        self.assertEqual(recording_merge.chapter_lines(members), ['00:00 Match 1 · 21:08'])

    def test_note_with_timestamp_or_newline_cannot_break_chapters(self):
        members = [{'duration': 60.0, 'note': '12:34\n00:00 vs X 1-0'}]
        self.assertEqual(recording_merge.chapter_lines(members), ['00:00 12:34 00:00 vs X 1-0'])

    def test_description_omits_chapter_block_below_three_members(self):
        members = [{'duration': 60.0, 'note': 'vs A 1-0'}, {'duration': 60.0, 'note': 'vs B 0-2'}]
        text = recording_merge.description('Sesi 11 Des 2026 20:21', members)
        self.assertIn('vs A 1-0', text)
        self.assertNotIn('\n00:00', text)

    def test_parts_respect_free_space_and_the_soft_cap(self):
        members = [{'duration': 3600.0, 'size': 2_500_000_000} for _ in range(4)]
        parts = recording_merge.split_parts(members, free_bytes=13 * 1024**3, max_seconds_soft=7200)
        self.assertEqual([len(part) for part in parts], [2, 2])
        with self.assertRaises(ValueError):
            recording_merge.split_parts(members, free_bytes=2 * 1024**3, max_seconds_soft=7200)

    def test_title_marks_parts_only_when_split(self):
        self.assertEqual(recording_merge.title('Sesi 11 Des 2026 20:21', 11, 1, 1),
                         'eFootball — Sesi 11 Des 2026 20:21 · 11 match')
        self.assertEqual(recording_merge.title('Sesi 11 Des 2026 20:21', 6, 2, 2),
                         'eFootball — Sesi 11 Des 2026 20:21 (2/2) · 6 match')


class DummyRunner:
    def __init__(self, root, duration=b'x' * 64):
        self.calls = []
        self.root = root
        self.duration = duration

    def __call__(self, command, **kwargs):
        self.calls.append(command)
        output = Path(command[-1])
        output.write_bytes(self.duration)
        return None


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.queue = self.root / 'uploads'
        self.queue.mkdir()
        self.members = []
        for index, (duration, size) in enumerate([(1097.0, 100), (1013.0, 200)], start=1):
            path = self.root / f'efootball-20261211-0{index}.mp4'
            path.write_bytes(bytes([index]) * size)
            manifest = self.queue / (chr(ord('a') + index) * 32 + '.json')
            manifest.write_text(json.dumps({
                'id': manifest.stem, 'phase': 'queued', 'file': str(path), 'size': size,
                'sha256': __import__('hashlib').sha256(path.read_bytes()).hexdigest(),
                'duration': duration, 'note': 'vs Budi 2-1' if index == 1 else 'vs Andi 1-3',
                'created': f'2026-12-11T2{index}:00:00+07:00'}))
            self.members.append(manifest)
            self.member_jobs = getattr(self, 'member_jobs', [])
            self.member_jobs.append(json.loads(manifest.read_text()))
        self.merge = {
            'id': 'f' * 32, 'kind': 'merge', 'session': '20261211-202128-fe86e5', 'part': 1,
            'file': str(self.root / 'efootball-merge-20261211-1.mp4'),
            'title': 'eFootball — Sesi 11 Des 2026 20:21 · 2 match',
            'members': [{key: job[key] for key in ('id', 'note', 'duration', 'file', 'size', 'sha256')}
                        for job in self.member_jobs]}
        self.merge.update(error='old failure', retry_at=123.0)
        self.runner = DummyRunner(self.root)
        self.inspect = lambda path: {'streams': [{'codec_type': 'video', 'codec_name': 'h264'},
                                                 {'codec_type': 'audio', 'codec_name': 'aac'}],
                                     'format': {'duration': '2110.0'}}
        self.scan = lambda path: True

    def test_concat_list_escapes_quotes(self):
        self.assertEqual(recording_merge.concat_list_text([Path("/a/it's.mp4")]),
                         "file '/a/it'\\''s.mp4'\n")

    def test_concat_copy_command_and_fallback_differ_only_in_codec_flags(self):
        copy = recording_merge.concat_command(Path('/tmp/list'), Path('/tmp/out.part'))
        fallback = recording_merge.fallback_command(Path('/tmp/list'), Path('/tmp/out.part'))
        self.assertEqual(copy[copy.index('-c') + 1], 'copy')
        self.assertIn('h264_videotoolbox', fallback)
        self.assertIn('-fps_mode', fallback)
        for command in (copy, fallback):
            self.assertEqual(command[-4:-2], ['-f', 'mp4'],
                             'the .part temporary has no muxer the extension can imply')

    def test_verify_uses_half_second_or_point_two_percent_tolerance(self):
        metadata = {'streams': [{'codec_type': 'video', 'codec_name': 'h264'},
                                {'codec_type': 'audio', 'codec_name': 'aac'}],
                    'format': {'duration': '100.4'}}
        self.assertTrue(recording_merge.verify_merged(Path('/x'), 100.0, lambda path: metadata))
        metadata['format']['duration'] = '101.0'
        self.assertFalse(recording_merge.verify_merged(Path('/x'), 100.0, lambda path: metadata))

    def test_scan_command_checks_all_packets_without_reencode(self):
        cmd = recording_merge.scan_command(Path('/tmp/merged.mp4'))
        self.assertEqual(cmd[0], recording_merge.FFMPEG)
        self.assertIn('copy', cmd)
        self.assertEqual(cmd[-2:], ['null', '-'])
        self.assertIn('/tmp/merged.mp4', cmd)

    def test_build_rejects_failed_packet_scan_and_keeps_originals(self):
        with self.assertRaises(ValueError):
            recording_merge.build(self.merge, queue=self.queue, runner=self.runner,
                                  inspect=self.inspect, scan=lambda path: False,
                                  free_bytes=50 * 1024**3)
        for member in self.members:
            data = json.loads(member.read_text())
            self.assertEqual(data['phase'], 'queued')
            self.assertTrue(Path(data['file']).exists())

    def test_build_marks_members_and_writes_manifest(self):
        job = recording_merge.build(self.merge, queue=self.queue, runner=self.runner,
                                    inspect=self.inspect, scan=self.scan, free_bytes=50 * 1024**3)
        self.assertEqual(job['kind'], 'merge')
        self.assertEqual(job['phase'], 'queued')
        self.assertEqual(job['duration'], 2110.0)
        self.assertEqual(job['size'], 64)
        self.assertNotIn('error', job)
        self.assertNotIn('retry_at', job)
        self.assertIn('vs Budi 2-1', job['description'])
        self.assertEqual(json.loads((self.queue / (job['id'] + '.json')).read_text())['sha256'],
                         job['sha256'])
        for member in self.members:
            data = json.loads(member.read_text())
            self.assertEqual(data['phase'], 'merged')
            self.assertEqual(data['merged_into'], job['id'])

    def test_disk_failure_keeps_members_untouched_and_removes_temp(self):
        def fail(command, **kwargs):
            Path(command[-1]).write_bytes(b'partial')
            raise __import__('subprocess').CalledProcessError(1, ['ffmpeg'])
        with self.assertRaises(__import__('subprocess').CalledProcessError):
            recording_merge.build(self.merge, queue=self.queue, runner=fail,
                                  inspect=self.inspect, free_bytes=50 * 1024**3)
        for member in self.members:
            self.assertEqual(json.loads(member.read_text())['phase'], 'queued')
        self.assertEqual([path.name for path in self.root.glob('*.part')], [])

    def test_upload_sends_the_manifest_description(self):
        import youtube_upload
        client = youtube_upload.Client(self.root)
        bodies = []

        def request(url, method='GET', data=None, headers=None):
            if method == 'POST':
                bodies.append(json.loads(data))
                return 200, {'Location': 'https://www.googleapis.com/upload/youtube/v3/videos?s=1'}, {}
            return 200, {}, {'id': 'video'}
        client.channel = lambda: {'id': 'channel', 'status': {}}
        client.request = request
        manifest = {'id': 'f' * 32, 'file': str(self.root / 'merged.mp4'), 'size': 64,
                    'title': 't', 'duration': 10, 'description': 'custom\n00:00 vs A 1-0'}
        (self.root / 'merged.mp4').write_bytes(b'x' * 64)
        self.assertEqual(client.upload(manifest, lambda value: None), 'video')
        self.assertEqual(bodies[0]['snippet']['description'], 'custom\n00:00 vs A 1-0')


class NoteTests(UploadFixture):
    def test_note_is_saved_trimmed_and_limited(self):
        self.assertEqual(recording.main(['note', self.session, '  vs Budi 2-1  ']), 0)
        self.assertEqual(json.loads(self.path.read_text())['note'], 'vs Budi 2-1')
        with self.assertRaises(ValueError):
            recording.note_recording(self.session, 'a' * 61)
        with self.assertRaises(ValueError):
            recording.note_recording(self.session, 'vs A\n00:00')

    def test_note_refused_after_member_is_merged(self):
        self.write({'id': self.session, 'phase': 'merged', 'merged_into': 'b' * 32})
        with self.assertRaises(RuntimeError):
            recording.note_recording(self.session, 'vs A 1-0')

    def test_members_are_not_pending_uploads_and_not_scheduled(self):
        for phase in ('pending_merge', 'merged'):
            self.write({'id': self.session, 'phase': phase})
            self.assertFalse(recording.pending_session_upload(recording.read_json(self.path)))
        queued = self.queue / ('b' * 32 + '.json')
        recording.save_json(queued, {'id': 'b' * 32, 'phase': 'queued', 'created': '2026-12-11T21:00:00+07:00'})
        merge = self.queue / ('c' * 32 + '.json')
        recording.save_json(merge, {'id': 'c' * 32, 'kind': 'merge', 'phase': 'queued',
                                    'session_started_at': 1000.0, 'created': '2026-12-10T21:00:00+07:00'})
        with patch.object(recording, 'config', return_value={}):
            paths, _ = recording.ready_uploads()
        self.assertEqual([path.name for path in paths], ['c' * 32 + '.json', 'b' * 32 + '.json'])

    def test_merge_jobs_still_building_or_failed_are_not_upload_candidates(self):
        for phase in ('merging', 'merge_failed'):
            self.write({'id': self.session, 'kind': 'merge', 'phase': phase,
                        'file': str(self.root / 'not-created-yet.mp4')})
            self.assertFalse(recording.pending_session_upload(recording.read_json(self.path)))
            with patch.object(recording, 'config', return_value={}):
                paths, _ = recording.ready_uploads()
            self.assertEqual(paths, [])


class ScheduleTests(UploadFixture):
    def setUp(self):
        super().setUp()
        self.sessions = self.root / 'sessions'
        self.sessions.mkdir()
        self.videos = self.root / 'videos'
        self.videos.mkdir()
        self.stack.enter_context(patch.object(recording_merge, 'SESSION_ROOT', self.sessions))
        self.stack.enter_context(patch.object(recording, 'live_state', return_value={'phase': 'idle'}))
        self.stack.enter_context(patch.object(recording, 'config',
                                              return_value={'recordings_directory': str(self.videos)}))
        self.stack.enter_context(patch.object(recording, 'recordings_directory', return_value=self.videos))
        self.started = Mock(return_value=4242)
        self.stack.enter_context(patch.object(recording, 'start_merge', self.started))

    def add_session(self, name, started, ended, matches, missing=()):
        folder = self.sessions / name
        folder.mkdir(parents=True)
        (folder / 'summary.json').write_text(json.dumps(
            {'started_at': started, 'ended_at': ended, 'activities': []}))
        ids = []
        for index, finished in enumerate(matches, start=1):
            session_id = hashlib.md5(f'{name}-{index}'.encode()).hexdigest()
            path = self.videos / f'{name}-{index}.mp4'
            if index not in missing:
                path.write_bytes(b'x' * 100)
            created = dt.datetime.fromtimestamp(finished, dt.timezone(dt.timedelta(hours=7))).isoformat()
            recording.save_json(self.queue / (session_id + '.json'), {
                'id': session_id, 'phase': 'pending_merge', 'net_session': name,
                'file': str(path), 'size': 100,
                'sha256': hashlib.sha256(b'x' * 100).hexdigest(), 'duration': 600.0,
                'created': created, 'auto_upload': True})
            ids.append(session_id)
        return ids

    def test_oldest_due_session_wins_and_idle_session_is_released(self):
        now = time.time()
        self.add_session('oldest', now - 90000, now - 86400, [now - 89000, now - 88000])
        self.add_session('newer', now - 7200, now - 3600, [now - 6000, now - 4000])
        self.add_session('open', now - 9000, None, [now - 8000, now - 7200])
        started = recording.merge_due(now=now)
        self.assertEqual(len(started), 1)
        self.assertEqual(recording.read_json(self.queue / (started[0] + '.json'))['session'], 'oldest')

    def test_short_match_member_is_promoted_instead_of_merged(self):
        now = time.time()
        members = self.add_session('shorts', now - 9000, now - 3600, [now - 8000, now - 6000, now - 4000])
        short = recording.read_json(self.queue / (members[1] + '.json'))
        short['duration'] = 10.956667
        recording.save_json(self.queue / (members[1] + '.json'), short)
        started = recording.merge_due(now=now)
        self.assertEqual(len(started), 1)
        self.assertEqual(recording.read_json(self.queue / (members[1] + '.json'))['phase'], 'queued')
        merge = recording.read_json(self.queue / (started[0] + '.json'))
        self.assertEqual([member['id'] for member in merge['members']], [members[0], members[2]])

    def test_single_member_group_is_promoted_instead_of_merged(self):
        now = time.time()
        [member] = self.add_session('solo', now - 7200, now - 3600, [now - 4000])
        self.assertEqual(recording.merge_due(now=now), [])
        self.assertEqual(recording.read_json(self.queue / (member + '.json'))['phase'], 'queued')
        self.assertFalse([job for job in (recording.read_json(path) for path in self.queue.glob('*.json'))
                          if job.get('kind') == 'merge'])

    def test_no_merge_while_capture_active(self):
        with patch.object(recording, 'live_state', return_value={'phase': 'recording'}):
            self.assertEqual(recording.merge_due(now=time.time()), [])

    def test_merge_inflight_limit_defaults_to_three_and_clamps_config(self):
        self.assertEqual(recording.merge_inflight_limit({}), 3)
        self.assertEqual(recording.merge_inflight_limit({'merge_inflight_limit': 1}), 1)
        self.assertEqual(recording.merge_inflight_limit({'merge_inflight_limit': 99}), 8)
        self.assertEqual(recording.merge_inflight_limit({'merge_inflight_limit': 'bad'}), 3)

    def test_merge_due_pipelines_next_build_while_previous_upload_and_processing_run(self):
        now = time.time()
        self.add_session('pipe', now - 9000, now - 3600, [now - 8000, now - 4000])
        recording.save_json(self.queue / ('a' * 32 + '.json'), {
            'id': 'a' * 32, 'kind': 'merge', 'phase': 'uploading',
            'created': '2026-12-15T21:00:00+07:00'})
        recording.save_json(self.queue / ('b' * 32 + '.json'), {
            'id': 'b' * 32, 'kind': 'merge', 'phase': 'processing',
            'created': '2026-12-15T20:00:00+07:00'})
        self.assertEqual(len(recording.merge_due(now=now)), 1)

    def test_merge_due_respects_configured_inflight_limit(self):
        now = time.time()
        self.add_session('pipe', now - 9000, now - 3600, [now - 8000, now - 4000])
        for index in range(3):
            recording.save_json(self.queue / ((chr(ord('a') + index)) * 32 + '.json'), {
                'id': (chr(ord('a') + index)) * 32, 'kind': 'merge', 'phase': 'processing',
                'created': '2026-12-15T2%d:00:00+07:00' % index})
        with patch.object(recording, 'config', return_value={
                'recordings_directory': str(self.videos), 'merge_inflight_limit': 4}):
            self.assertEqual(len(recording.merge_due(now=now)), 1)

    def test_merge_due_blocks_when_inflight_limit_is_reached(self):
        now = time.time()
        self.add_session('pipe', now - 9000, now - 3600, [now - 8000, now - 4000])
        for index in range(3):
            recording.save_json(self.queue / ((chr(ord('a') + index)) * 32 + '.json'), {
                'id': (chr(ord('a') + index)) * 32, 'kind': 'merge', 'phase': 'processing',
                'created': '2026-12-15T2%d:00:00+07:00' % index})
        self.assertEqual(recording.merge_due(now=now), [])

    def test_merge_due_waits_for_a_backoff_merging_job(self):
        now = time.time()
        self.add_session('pipe', now - 9000, now - 3600, [now - 8000, now - 4000])
        recording.save_json(self.queue / ('a' * 32 + '.json'), {
            'id': 'a' * 32, 'kind': 'merge', 'phase': 'merging',
            'retry_at': now + 300, 'created': '2026-12-15T21:00:00+07:00'})
        started = Mock(return_value=4242)
        with patch.object(recording, 'start_merge', started):
            self.assertEqual(recording.merge_due(now=now), [])
        started.assert_not_called()

    def test_split_session_remaining_part_reuses_original_part_number(self):
        now = time.time()
        members = self.add_session('split', now - 9000, now - 3600,
                                   [now - 8000 + index * 600 for index in range(8)])
        cfg = {'recordings_directory': str(self.videos), 'merge_max_hours': 1}
        with patch.object(recording, 'config', return_value=cfg):
            first = recording.merge_due(now=now)
            self.assertEqual(len(first), 1)
            part1 = recording.read_json(self.queue / (first[0] + '.json'))
            self.assertEqual((part1['part'], part1['parts'], len(part1['members'])), (1, 2, 6))
            self.assertIn('(1/2)', part1['title'])
            for entry in part1['members']:
                path = self.queue / (entry['id'] + '.json')
                job = recording.read_json(path)
                job.update(phase='merged', merged_into=first[0])
                recording.save_json(path, job)
            part1['phase'] = 'uploading'
            recording.save_json(self.queue / (first[0] + '.json'), part1)
            second = recording.merge_due(now=now)
        self.assertEqual(len(second), 1)
        part2 = recording.read_json(self.queue / (second[0] + '.json'))
        self.assertEqual((part2['part'], part2['parts'], len(part2['members'])), (2, 2, 2))
        self.assertIn('(2/2)', part2['title'])
        self.assertTrue(part2['title'].endswith('· 2 match'))
        self.assertEqual({member['id'] for member in part2['members']}, set(members[6:]))

    def test_single_member_day_does_not_block_the_next_due_session(self):
        now = time.time()
        lone = self.add_legacy_member(now - 7200)
        pair = self.add_session('pair', now - 9000, now - 3600, [now - 8000, now - 4000])
        started = recording.merge_due(now=now)
        self.assertEqual(len(started), 1)
        self.assertEqual(recording.read_json(self.queue / (started[0] + '.json'))['session'], 'pair')
        merges = [recording.read_json(path) for path in self.queue.glob('*.json')
                  if recording.read_json(path).get('kind') == 'merge']
        self.assertEqual(len(merges), 1)
        self.assertEqual([m['id'] for m in merges[0]['members']], pair)
        self.assertNotIn(lone, [m['id'] for m in merges[0]['members']])

    def add_legacy_member(self, created):
        path = self.videos / 'lone.mp4'
        path.write_bytes(b'x' * 100)
        session_id = hashlib.md5(b'lone').hexdigest()
        recording.save_json(self.queue / (session_id + '.json'), {
            'id': session_id, 'phase': 'waiting_upload_limit', 'file': str(path), 'size': 100,
            'duration': 600.0,
            'created': dt.datetime.fromtimestamp(created, dt.timezone(dt.timedelta(hours=7))).isoformat()})
        return session_id

    def test_unmergeable_member_is_dropped_but_the_rest_still_merges(self):
        now = time.time()
        members = self.add_session('mixed', now - 9000, now - 3600,
                                   [now - 8000, now - 6000, now - 4000], missing=(1,))
        self.assertEqual(len(recording.merge_due(now=now)), 1)
        self.assertEqual(recording.read_json(self.queue / (members[0] + '.json'))['phase'], 'queued')
        job = next(recording.read_json(path) for path in self.queue.glob('*.json')
                   if recording.read_json(path).get('kind') == 'merge')
        self.assertEqual([member['id'] for member in job['members']], [members[1], members[2]])


class CompactPlanTests(UploadFixture):
    def setUp(self):
        super().setUp()
        self.videos = self.root / 'videos'
        self.videos.mkdir()
        self.now = dt.datetime.fromisoformat('2026-12-12T12:00:00+07:00').timestamp()
        self.stack.enter_context(patch.object(recording_merge, 'SESSION_ROOT', self.root / 'sessions'))

    def add(self, day, hour, minutes=30, **extra):
        created = f'2026-12-{day:02d}T{hour:02d}:00:00+07:00'
        session_id = hashlib.md5(f'{created}-{minutes}-{extra}'.encode()).hexdigest()
        path = self.videos / f'{session_id}.mp4'
        path.write_bytes(b'x' * 100)
        job = {'id': session_id, 'phase': 'waiting_upload_limit', 'file': str(path), 'size': 100,
               'sha256': hashlib.sha256(b'x' * 100).hexdigest(),
               'duration': minutes * 60.0, 'created': created, 'auto_upload': True}
        job.update(extra)
        recording.save_json(self.queue / (session_id + '.json'), job)
        return job

    def plan(self, **kwargs):
        return recording_merge.plan(
            [recording.read_json(path) for path in self.queue.glob('*.json')], now=self.now,
            free_bytes=200 * 1024**3, max_seconds_soft=4 * 3600, **kwargs)

    def test_pack_merges_across_days_up_to_four_hours(self):
        for hour in (18, 19, 20, 21):
            self.add(1, hour)
            self.add(2, hour)
        [manifest] = self.plan(compact=True)
        self.assertEqual(len(manifest['members']), 8)
        self.assertEqual(manifest['label'], '01–02 Des 2026')
        self.assertEqual(manifest['title'], 'eFootball — 01–02 Des 2026 · 8 match')

    def test_pack_stops_at_the_soft_cap_and_leaves_the_rest_for_the_next_run(self):
        for index in range(10):
            self.add(1 + index // 6, 18 + index % 6)
        [first] = self.plan(compact=True)
        self.assertEqual(len(first['members']), 8)

    def test_explicit_day_merge_ignores_packing(self):
        self.add(1, 18)
        self.add(1, 19)
        self.add(2, 18)
        self.add(2, 19)
        [manifest] = self.plan(compact=True, only_key='day:2026-12-01', force=True)
        self.assertEqual([member['created'][:10] for member in manifest['members']],
                         ['2026-12-01', '2026-12-01'])
        self.assertEqual(manifest['day'], '2026-12-01')

    def test_sessions_are_never_packed_with_backlog_days(self):
        for hour in (18, 19):
            self.add(1, hour)
            self.add(2, hour)
        for hour in (18, 19):
            self.add(3, hour, net_session='20261203-180000-abcdef', phase='pending_merge')
        groups = recording_merge.compact_groups(
            [recording.read_json(path) for path in self.queue.glob('*.json')],
            now=self.now, max_seconds=4 * 3600)
        sessions = [group for group in groups if group['key'].startswith('session:')]
        packs = [group for group in groups if group['key'].startswith('pack:')]
        self.assertEqual(len(sessions), 1)
        self.assertEqual(len(packs), 1)
        self.assertEqual({member.get('net_session') for member in packs[0]['members']}, {None})
        self.assertEqual(len(packs[0]['members']), 4)
        self.assertEqual(len(sessions[0]['members']), 2)

    def test_tiny_recording_is_promoted_instead_of_merged(self):
        for hour in (18, 19, 20):
            self.add(1, hour)
        tiny = self.add(1, 21, minutes=0)
        result = self.plan(compact=True)
        self.assertEqual([entry['id'] for entry in result if entry.get('promote')], [tiny['id']])
        manifest = next(entry for entry in result if entry.get('kind') == 'merge')
        self.assertEqual(len(manifest['members']), 3)

    def test_disk_blocked_member_waits_instead_of_being_uploaded_alone(self):
        self.add(1, 18, minutes=60)
        self.add(1, 19, minutes=60)
        result = recording_merge.plan(
            [recording.read_json(path) for path in self.queue.glob('*.json')],
            now=self.now, free_bytes=200, max_seconds_soft=4 * 3600, compact=True)
        self.assertEqual(result, [])

    def test_next_pack_starts_while_previous_video_is_processing(self):
        for hour in (18, 19):
            self.add(1, hour, minutes=120)
        busy_id = 'd' * 32
        recording.save_json(self.queue / (busy_id + '.json'),
                            {'id': busy_id, 'kind': 'merge', 'phase': 'processing',
                             'created': '2026-12-01T00:00:00+07:00'})
        started = Mock(return_value=9)
        with patch.object(recording, 'live_state', return_value={'phase': 'idle'}), \
                patch.object(recording, 'config', return_value={'recordings_directory': str(self.videos)}), \
                patch.object(recording, 'recordings_directory', return_value=self.videos), \
                patch.object(recording, 'start_merge', started):
            result = recording.merge_due(now=self.now)
        self.assertEqual(len(result), 1)
        started.assert_called_once()

    def test_uploading_merge_does_not_block_the_next_pack(self):
        for hour in (18, 19):
            self.add(1, hour, minutes=120)
        busy_id = 'd' * 32
        recording.save_json(self.queue / (busy_id + '.json'),
                            {'id': busy_id, 'kind': 'merge', 'phase': 'uploading',
                             'created': '2026-12-01T00:00:00+07:00'})
        started = Mock(return_value=9)
        with patch.object(recording, 'live_state', return_value={'phase': 'idle'}), \
                patch.object(recording, 'config', return_value={'recordings_directory': str(self.videos)}), \
                patch.object(recording, 'recordings_directory', return_value=self.videos), \
                patch.object(recording, 'start_merge', started):
            self.assertEqual(len(recording.merge_due(now=self.now)), 1)
        started.assert_called_once()

    def test_two_processing_merges_allow_a_third_pack_but_three_stop_a_fourth(self):
        for hour in (18, 19):
            self.add(1, hour, minutes=120)
        for index in range(2):
            busy_id = str(index) * 32
            recording.save_json(self.queue / (busy_id + '.json'),
                                {'id': busy_id, 'kind': 'merge', 'phase': 'processing',
                                 'created': '2026-12-01T00:00:00+07:00'})
        with patch.object(recording, 'live_state', return_value={'phase': 'idle'}), \
                patch.object(recording, 'config', return_value={'recordings_directory': str(self.videos)}), \
                patch.object(recording, 'recordings_directory', return_value=self.videos), \
                patch.object(recording, 'start_merge', Mock(return_value=9)):
            self.assertEqual(len(recording.merge_due(now=self.now)), 1)
        for path in self.queue.glob('*.json'):
            job = recording.read_json(path)
            if job.get('kind') == 'merge' and job.get('phase') == 'merging':
                job['phase'] = 'processing'
                recording.save_json(path, job)
        with patch.object(recording, 'live_state', return_value={'phase': 'idle'}), \
                patch.object(recording, 'config', return_value={'recordings_directory': str(self.videos)}), \
                patch.object(recording, 'recordings_directory', return_value=self.videos), \
                patch.object(recording, 'start_merge', Mock(return_value=9)):
            self.assertEqual(recording.merge_due(now=self.now), [])

    def test_scheduler_packs_backlog_by_default(self):
        for hour in (18, 19, 20):
            self.add(1, hour, minutes=60)
            self.add(2, hour, minutes=60)
        started = Mock(return_value=7)
        with patch.object(recording, 'live_state', return_value={'phase': 'idle'}), \
                patch.object(recording, 'config', return_value={'recordings_directory': str(self.videos)}), \
                patch.object(recording, 'recordings_directory', return_value=self.videos), \
                patch.object(recording, 'start_merge', started):
            result = recording.merge_due(now=self.now)
        self.assertEqual(len(result), 1)
        started.assert_called_once()
        manifest = recording.read_json(recording.QUEUE / (result[0] + '.json'))
        self.assertEqual(len(manifest['members']), 4)


class DeletionTests(UploadFixture):
    def setUp(self):
        super().setUp()
        self.videos = self.root / 'videos'
        self.videos.mkdir()
        self.file = self.videos / 'match.mp4'
        self.file.write_bytes(b'video')
        self.raw = self.videos / 'match.capture.mp4'
        self.raw.write_bytes(b'rawcapture')
        self.merge_id = 'f' * 32
        self.member = self.queue / (self.session + '.json')
        recording.save_json(self.member, {
            'id': self.session, 'phase': 'merged', 'merged_into': self.merge_id,
            'file': str(self.file), 'size': self.file.stat().st_size,
            'raw_file': str(self.raw), 'raw_size': self.raw.stat().st_size,
            'sha256': hashlib.sha256(b'video').hexdigest(),
            'raw_sha256': hashlib.sha256(b'rawcapture').hexdigest(),
            'created': '2026-12-11T21:00:00+07:00', 'delete_after_upload': True})
        self.merge_job = {'id': self.merge_id, 'kind': 'merge', 'phase': 'queued',
                          'members': [{'id': self.session}], 'attempts': 0}

    def test_verified_merge_deletes_members_and_raw_captures(self):
        result = recording_merge.delete_members(self.merge_job, queue=self.queue, directory=self.videos)
        self.assertEqual(sorted(result['deleted']), sorted([self.file.name, self.raw.name]))
        stored = json.loads(self.member.read_text())
        self.assertTrue(stored['local_deleted'])
        self.assertTrue(stored['raw_local_deleted'])
        self.assertFalse(self.file.exists())
        self.assertFalse(self.raw.exists())

    def test_raw_capture_that_is_the_same_file_is_deleted_once(self):
        recording.save_json(self.member, dict(json.loads(self.member.read_text()), raw_file=str(self.file)))
        result = recording_merge.delete_members(self.merge_job, queue=self.queue, directory=self.videos)
        self.assertEqual(result['deleted'], [self.file.name])
        stored = json.loads(self.member.read_text())
        self.assertTrue(stored['local_deleted'])
        self.assertTrue(stored['raw_local_deleted'])
        self.assertFalse(self.file.exists())

    def test_changed_member_is_kept_and_reported(self):
        self.file.write_bytes(b'changed')
        result = recording_merge.delete_members(self.merge_job, queue=self.queue, directory=self.videos)
        self.assertTrue(self.file.exists())
        self.assertIn(self.file.name, result['kept'])
        self.assertFalse(json.loads(self.member.read_text()).get('local_deleted'))

    def test_uploaded_merge_deletes_members_after_the_merged_file(self):
        merged = self.videos / 'merged.mp4'
        merged.write_bytes(b'merged')
        merge_path = self.queue / (self.merge_id + '.json')
        recording.save_json(merge_path, dict(self.merge_job, file=str(merged), size=6,
                                             sha256=hashlib.sha256(b'merged').hexdigest(),
                                             youtube_verified=True, delete_after_upload=True))
        with patch.object(recording, 'config', return_value={'recordings_directory': str(self.videos),
                                                             'channel_handle': '@x'}), \
                patch.object(recording, 'Client'), \
                patch.object(recording, 'notify'):
            recording.upload_one(merge_path)
        self.assertFalse(merged.exists())
        self.assertFalse(self.file.exists())
        self.assertFalse(self.raw.exists())

    def test_first_verification_deletes_members_too(self):
        merged = self.videos / 'merged.mp4'
        merged.write_bytes(b'merged')
        merge_path = self.queue / (self.merge_id + '.json')
        recording.save_json(merge_path, dict(self.merge_job, file=str(merged), size=6,
                                             sha256=hashlib.sha256(b'merged').hexdigest(),
                                             channel_id='chan', delete_after_upload=True))
        client = Mock()
        client.configured.return_value = True
        client.upload.return_value = 'vid123'
        client.video.return_value = {}
        with patch.object(recording, 'config', return_value={'recordings_directory': str(self.videos),
                                                             'channel_handle': '@x'}), \
                patch.object(recording, 'Client', return_value=client), \
                patch.object(recording, 'verify_video', return_value=True), \
                patch.object(recording, 'validated_upload_duration', return_value=42.0), \
                patch.object(recording, 'notify'):
            recording.upload_one(merge_path)
        self.assertFalse(merged.exists())
        self.assertFalse(self.file.exists())
        self.assertFalse(self.raw.exists())

    def test_upload_verification_is_idempotent_when_merge_already_deleted_originals(self):
        merged = self.videos / 'merged.mp4'
        merged.write_bytes(b'merged')
        merge_path = self.queue / (self.merge_id + '.json')
        recording.save_json(merge_path, dict(self.merge_job, file=str(merged), size=6,
                                             sha256=hashlib.sha256(b'merged').hexdigest(),
                                             youtube_verified=True, delete_after_upload=True))
        self.file.unlink()
        self.raw.unlink()
        member = json.loads(self.member.read_text())
        member.update(local_deleted=True, raw_local_deleted=True)
        recording.save_json(self.member, member)
        with patch.object(recording, 'config', return_value={'recordings_directory': str(self.videos),
                                                             'channel_handle': '@x'}), \
                patch.object(recording, 'Client'), \
                patch.object(recording, 'notify'):
            recording.upload_one(merge_path)
        self.assertFalse(merged.exists())
        stored = json.loads(self.member.read_text())
        self.assertTrue(stored['local_deleted'])
        self.assertTrue(stored['raw_local_deleted'])

    def test_third_failure_returns_members_to_queued(self):
        path = self.queue / (self.merge_id + '.json')
        recording.save_json(path, dict(self.merge_job, file=str(self.videos / 'missing.mp4')))
        self.assertEqual(recording_merge.fail(self.merge_id, queue=self.queue, error='boom')['attempts'], 1)
        self.assertEqual(json.loads(self.member.read_text())['phase'], 'merged')
        recording_merge.fail(self.merge_id, queue=self.queue, error='boom')
        job = recording_merge.fail(self.merge_id, queue=self.queue, error='boom')
        self.assertEqual((job['phase'], job['attempts']), ('merge_failed', 3))
        self.assertEqual(json.loads(self.member.read_text())['phase'], 'queued')
        self.assertNotIn('merged_into', json.loads(self.member.read_text()))


class MergeWorkerTests(UploadFixture):
    def setUp(self):
        super().setUp()
        self.videos = self.root / 'videos'
        self.videos.mkdir()
        self.file = self.videos / 'match.mp4'
        self.file.write_bytes(b'video')
        self.raw = self.videos / 'match.capture.mp4'
        self.raw.write_bytes(b'rawcapture')
        self.merge_id = 'f' * 32
        self.member_path = self.queue / (self.session + '.json')
        self.member = {
            'id': self.session, 'phase': 'pending_merge', 'file': str(self.file),
            'size': self.file.stat().st_size, 'raw_file': str(self.raw),
            'raw_size': self.raw.stat().st_size,
            'sha256': hashlib.sha256(b'video').hexdigest(),
            'raw_sha256': hashlib.sha256(b'rawcapture').hexdigest(),
            'duration': 60.0, 'created': '2026-12-15T21:00:00+07:00', 'delete_after_upload': True}
        recording.save_json(self.member_path, self.member)
        self.merge_path = self.queue / (self.merge_id + '.json')
        self.merge_file = self.videos / 'merged.mp4'
        self.merge_job = {'id': self.merge_id, 'kind': 'merge', 'phase': 'merging',
                          'file': str(self.merge_file), 'members': [{'id': self.session}],
                          'created': '2026-12-15T21:01:00+07:00'}
        recording.save_json(self.merge_path, self.merge_job)
        self.start_upload = self.stack.enter_context(
            patch.object(recording, 'start_session_upload', return_value=999))
        self.stack.enter_context(patch.object(
            recording, 'config', return_value={'recordings_directory': str(self.videos)}))
        self.stack.enter_context(patch.object(
            recording, 'recordings_directory', return_value=self.videos))

    def fake_build(self, job, **kwargs):
        self.merge_file.write_bytes(b'merged')
        manifest = dict(job, kind='merge', phase='queued', file=str(self.merge_file),
                        size=6, sha256=hashlib.sha256(b'merged').hexdigest(), duration=60.0,
                        members=[recording.read_json(self.member_path)])
        recording.save_json(self.merge_path, manifest)
        member = recording.read_json(self.member_path)
        member.update(phase='merged', merged_into=self.merge_id)
        recording.save_json(self.member_path, member)
        return manifest

    def test_merge_worker_deletes_originals_after_successful_build(self):
        with patch.object(recording_merge, 'build', side_effect=self.fake_build):
            self.assertEqual(recording.merge_worker(self.merge_id), 0)
        self.assertFalse(self.file.exists())
        self.assertFalse(self.raw.exists())
        self.assertTrue(self.merge_file.exists())
        stored = json.loads(self.member_path.read_text())
        self.assertTrue(stored['local_deleted'])
        self.assertTrue(stored['raw_local_deleted'])
        self.start_upload.assert_called_once_with(self.merge_id)

    def test_merge_worker_keeps_originals_when_build_fails(self):
        with patch.object(recording_merge, 'build', side_effect=ValueError('boom')):
            self.assertEqual(recording.merge_worker(self.merge_id), 1)
        self.assertTrue(self.file.exists())
        self.assertTrue(self.raw.exists())
        self.start_upload.assert_not_called()
        self.assertEqual(json.loads(self.member_path.read_text())['phase'], 'pending_merge')

    def test_merge_worker_records_failure_when_recording_directory_unavailable(self):
        with patch.object(recording, 'recordings_directory', side_effect=RuntimeError('drive offline')):
            self.assertEqual(recording.merge_worker(self.merge_id), 1)
        self.start_upload.assert_not_called()
        job = json.loads(self.merge_path.read_text())
        self.assertEqual((job['phase'], job['attempts']), ('merging', 1))
        self.assertTrue(self.file.exists())

    def test_merge_worker_still_uploads_when_cleanup_raises(self):
        with patch.object(recording_merge, 'build', side_effect=self.fake_build), \
                patch.object(recording_merge, 'delete_members', side_effect=OSError('disk busy')) as cleanup:
            self.assertEqual(recording.merge_worker(self.merge_id), 0)
        cleanup.assert_called_once()
        self.start_upload.assert_called_once_with(self.merge_id)


class StatusTests(UploadFixture):
    def setUp(self):
        super().setUp()
        self.videos = self.root / 'videos'
        self.videos.mkdir()
        self.stack.enter_context(patch.object(recording_merge, 'SESSION_ROOT', self.root / 'sessions'))
        self.stack.enter_context(patch.object(recording, 'live_state', return_value={'phase': 'idle'}))
        self.stack.enter_context(patch.object(recording, 'config', return_value={
            'recordings_directory': str(self.videos), 'channel_handle': '@x', 'merge_max_hours': 4}))
        self.stack.enter_context(patch.object(recording, 'recordings_directory', return_value=self.videos))

    def add_member(self, created, minutes):
        path = self.videos / f'{created[:10]}-{created[11:13]}.mp4'
        path.write_bytes(b'x' * 100)
        session_id = hashlib.md5(created.encode()).hexdigest()
        recording.save_json(self.queue / (session_id + '.json'), {
            'id': session_id, 'phase': 'pending_merge', 'file': str(path), 'size': 100,
            'duration': minutes * 60.0, 'created': created})

    def test_reports_active_progress_pending_pack_and_completed(self):
        now = dt.datetime.fromisoformat('2026-12-14T21:00:00+07:00').timestamp()
        recording.save_json(self.queue / ('e' * 32 + '.json'), {
            'id': 'e' * 32, 'kind': 'merge', 'phase': 'uploading',
            'title': 'eFootball — 09 Des 2026 · 14 match', 'size': 1000, 'bytes_uploaded': 250,
            'created': '2026-12-14T20:00:00+07:00'})
        recording.save_json(self.queue / ('d' * 32 + '.json'), {
            'id': 'd' * 32, 'kind': 'merge', 'phase': 'processing',
            'title': 'eFootball — 21 Nov 2026 · 9 match', 'url': 'https://youtu.be/xyz',
            'size': 1000, 'bytes_uploaded': 1000, 'created': '2026-12-14T19:00:00+07:00'})
        recording.save_json(self.queue / ('f' * 32 + '.json'), {
            'id': 'f' * 32, 'kind': 'merge', 'phase': 'uploaded',
            'title': 'eFootball — 01 Des 2026 · 3 match', 'url': 'https://youtu.be/abc',
            'youtube_verified': True, 'verified_at': '2026-12-14T17:06:42+07:00',
            'duration': 2543.0, 'members': [], 'created': '2026-12-14T16:00:00+07:00'})
        self.add_member('2026-12-11T18:00:00+07:00', 15)
        self.add_member('2026-12-11T19:00:00+07:00', 10)
        self.add_member('2026-12-11T20:00:00+07:00', 0)
        data = recording.merge_status(now=now)
        self.assertEqual([item['phase'] for item in data['active']], ['processing', 'uploading'])
        self.assertEqual(data['active'][1]['percent'], 25)
        self.assertEqual(data['pending']['recordings'], 3)
        self.assertEqual(data['next_pack']['members'], 2)
        self.assertEqual(data['next_pack']['duration'], 1500.0)
        self.assertIsNone(data['blocked'])
        self.assertEqual(data['completed'][0]['url'], 'https://youtu.be/abc')
        text = recording.merge_status_text(data)
        self.assertIn('uploading', text)
        self.assertIn('(25%)', text)
        self.assertIn('https://youtu.be/xyz', text)
        self.assertIn('processing · menunggu YouTube', text)
        self.assertIn('Pack berikutnya: 11 Des 2026 · 2 match · 25:00', text)
        self.assertNotIn('Tertahan:', text)
        self.assertIn('https://youtu.be/abc', text)

    def test_reports_blocked_while_a_merge_build_is_running(self):
        now = dt.datetime.fromisoformat('2026-12-14T21:00:00+07:00').timestamp()
        recording.save_json(self.queue / ('e' * 32 + '.json'), {
            'id': 'e' * 32, 'kind': 'merge', 'phase': 'merging',
            'created': '2026-12-14T20:00:00+07:00'})
        data = recording.merge_status(now=now)
        self.assertEqual(data['blocked'], 'video lain sedang digabung')
        self.assertIn('Tertahan: video lain sedang digabung', recording.merge_status_text(data))

    def test_reports_blocked_when_inflight_slots_are_full(self):
        now = dt.datetime.fromisoformat('2026-12-14T21:00:00+07:00').timestamp()
        for index in range(recording.merge_inflight_limit({})):
            recording.save_json(self.queue / ((chr(ord('a') + index)) * 32 + '.json'), {
                'id': (chr(ord('a') + index)) * 32, 'kind': 'merge', 'phase': 'processing',
                'created': '2026-12-14T2%d:00:00+07:00' % index})
        data = recording.merge_status(now=now)
        self.assertEqual(data['blocked'], 'slot in-flight penuh')

    def test_queued_promoted_recordings_are_not_counted_as_waiting_to_merge(self):
        now = dt.datetime.fromisoformat('2026-12-14T21:00:00+07:00').timestamp()
        path = self.videos / 'tiny.mp4'
        path.write_bytes(b'x' * 10)
        recording.save_json(self.queue / ('c' * 32 + '.json'), {
            'id': 'c' * 32, 'phase': 'queued', 'net_session': '20261214-200000-abcdef',
            'file': str(path), 'size': 10, 'duration': 1.3,
            'created': '2026-12-14T20:05:00+07:00'})
        data = recording.merge_status(now=now)
        self.assertEqual(data['pending']['recordings'], 0)
        self.assertIsNone(data['next_pack'])

    def test_no_limit_file_is_reported_as_free(self):
        now = dt.datetime.fromisoformat('2026-12-14T21:00:00+07:00').timestamp()
        data = recording.merge_status(now=now)
        self.assertIsNone(data['limit'])
        self.assertIn('batas harian: bebas', recording.merge_status_text(data))
        self.assertIn('Aktif: tidak ada', recording.merge_status_text(data))


class MergeWatchTests(UploadFixture):
    def setUp(self):
        super().setUp()
        self.videos = self.root / 'videos'
        self.videos.mkdir()
        self.sessions = self.root / 'sessions'
        self.sessions.mkdir()
        self.logs = self.root / 'logs'
        self.logs.mkdir()
        self.stack.enter_context(patch.object(recording_merge, 'SESSION_ROOT', self.sessions))
        self.stack.enter_context(patch.object(recording, 'live_state', return_value={'phase': 'idle'}))
        self.stack.enter_context(patch.object(recording, 'LOGS', self.logs))

    def ended(self, name, ended, count=1):
        folder = self.sessions / name
        folder.mkdir(parents=True)
        now = time.time()
        members = []
        for index in range(count):
            path = self.videos / f'{name}-{index}.mp4'
            path.write_bytes(b'x' * 100)
            sid = hashlib.md5(f'{name}-{index}'.encode()).hexdigest()
            created = ended - 600 - index * 300
            recording.save_json(self.queue / (sid + '.json'), {
                'id': sid, 'phase': 'pending_merge', 'net_session': name, 'file': str(path),
                'size': 100, 'duration': 300.0,
                'created': dt.datetime.fromtimestamp(created,
                                                      dt.timezone(dt.timedelta(hours=7))).isoformat()})
            members.append(sid)
        (folder / 'summary.json').write_text(json.dumps(
            {'started_at': ended - 3600, 'ended_at': ended, 'activities': []}))
        return members

    def test_watcher_starts_the_merge_for_its_ended_session(self):
        members = self.ended('sess', time.time() - 3600, count=2)
        mid = 'c' * 32
        def fake_merge_due(**kwargs):
            recording.save_json(self.queue / (mid + '.json'), {
                'id': mid, 'kind': 'merge', 'phase': 'merging',
                'members': [{'id': member} for member in members],
                'created': '2026-12-14T22:00:00+07:00'})
            return [mid]
        merged = Mock(side_effect=fake_merge_due)
        with patch.object(recording, 'merge_due', merged), \
                patch.object(recording.time, 'sleep', side_effect=AssertionError('should not sleep')):
            self.assertEqual(recording.merge_watch('session:sess'), 0)
        merged.assert_called_once()

    def test_watcher_is_not_blocked_by_uploading_or_processing_job(self):
        members = self.ended('sess', time.time() - 3600, count=2)
        mid = 'c' * 32
        for job_id, phase, hour in [('u' * 32, 'uploading', '22'), ('p' * 32, 'processing', '21')]:
            recording.save_json(self.queue / (job_id + '.json'), {
                'id': job_id, 'kind': 'merge', 'phase': phase,
                'created': f'2026-12-14T{hour}:00:00+07:00'})
        def fake_merge_due(**kwargs):
            recording.save_json(self.queue / (mid + '.json'), {
                'id': mid, 'kind': 'merge', 'phase': 'merging',
                'members': [{'id': member} for member in members],
                'created': '2026-12-14T22:00:00+07:00'})
            return [mid]
        merged = Mock(side_effect=fake_merge_due)
        with patch.object(recording, 'merge_due', merged), \
                patch.object(recording.time, 'sleep', side_effect=AssertionError('should not sleep')):
            self.assertEqual(recording.merge_watch('session:sess'), 0)
        merged.assert_called_once()

    def test_watcher_keeps_processing_remaining_part_after_first_merge_starts(self):
        members = self.ended('split', time.time() - 3600, count=2)
        part1_id, part2_id = 'c' * 32, 'd' * 32
        due_calls, sleeps = [], []

        def fake_merge_due(**kwargs):
            due_calls.append(kwargs)
            if len(due_calls) == 1:
                merge_id, target, part = part1_id, members[0], 1
            else:
                merge_id, target, part = part2_id, members[1], 2
            recording.save_json(self.queue / (merge_id + '.json'), {
                'id': merge_id, 'kind': 'merge', 'phase': 'merging', 'session': 'split',
                'members': [{'id': target}], 'part': part, 'parts': 2,
                'created': '2026-12-14T22:00:00+07:00'})
            return [merge_id]

        def fake_sleep(seconds):
            sleeps.append(seconds)
            path = self.queue / (members[0] + '.json')
            job = recording.read_json(path)
            job.update(phase='merged', merged_into=part1_id)
            recording.save_json(path, job)
            first = recording.read_json(self.queue / (part1_id + '.json'))
            first['phase'] = 'uploading'
            recording.save_json(self.queue / (part1_id + '.json'), first)

        with patch.object(recording, 'merge_due', Mock(side_effect=fake_merge_due)), \
                patch.object(recording.time, 'sleep', side_effect=fake_sleep):
            self.assertEqual(recording.merge_watch('session:split'), 0)
        self.assertEqual(len(due_calls), 2)
        self.assertEqual(sleeps, [30])
        self.assertEqual(recording.read_json(self.queue / (part2_id + '.json'))['part'], 2)

    def test_single_member_is_promoted_and_its_upload_started(self):
        [member] = self.ended('solo', time.time() - 3600, count=1)
        upload = Mock(return_value=42)
        def fake_merge_due(**kwargs):
            path = self.queue / (member + '.json')
            job = recording.read_json(path)
            job['phase'] = 'queued'
            recording.save_json(path, job)
            return []
        with patch.object(recording, 'merge_due', side_effect=fake_merge_due), \
                patch.object(recording, 'start_session_upload', upload), \
                patch.object(recording.time, 'sleep', side_effect=AssertionError('should not sleep')):
            self.assertEqual(recording.merge_watch('session:solo'), 0)
        upload.assert_called_once_with(member)

    def test_watcher_degrades_to_single_uploads_after_merge_failed(self):
        [member] = self.ended('broken', time.time() - 3600, count=1)
        path = self.queue / (member + '.json')
        job = recording.read_json(path)
        job['phase'] = 'queued'
        recording.save_json(path, job)
        failed = 'e' * 32
        recording.save_json(self.queue / (failed + '.json'), {
            'id': failed, 'kind': 'merge', 'phase': 'merge_failed', 'members': [{'id': member}],
            'created': '2026-12-14T22:00:00+07:00'})
        upload = Mock(return_value=55)
        with patch.object(recording, 'merge_due', Mock()) as merged, \
                patch.object(recording, 'start_session_upload', upload), \
                patch.object(recording.time, 'sleep', side_effect=AssertionError('should not sleep')):
            self.assertEqual(recording.merge_watch('session:broken'), 0)
        merged.assert_not_called()
        upload.assert_called_once_with(member)

    def test_watcher_waits_while_the_session_is_still_open(self):
        folder = self.sessions / 'open'
        folder.mkdir()
        now = time.time()
        (folder / 'summary.json').write_text(json.dumps(
            {'started_at': now - 600, 'ended_at': None, 'activities': []}))
        path = self.videos / 'open.mp4'
        path.write_bytes(b'x' * 100)
        sid = hashlib.md5(b'open').hexdigest()
        recording.save_json(self.queue / (sid + '.json'), {
            'id': sid, 'phase': 'pending_merge', 'net_session': 'open', 'file': str(path),
            'size': 100, 'duration': 300.0,
            'created': dt.datetime.fromtimestamp(now - 60, dt.timezone(dt.timedelta(hours=7))).isoformat()})
        merged = Mock()
        sleeps = []
        class Stop(Exception):
            pass
        def fake_sleep(seconds):
            sleeps.append(seconds)
            raise Stop
        with patch.object(recording, 'merge_due', merged), \
                patch.object(recording.time, 'sleep', side_effect=fake_sleep):
            with self.assertRaises(Stop):
                recording.merge_watch('session:open')
        merged.assert_not_called()
        self.assertEqual(sleeps, [30])

    def test_watcher_exits_when_nothing_is_pending_anymore(self):
        with patch.object(recording, 'merge_due', Mock()), \
                patch.object(recording.time, 'sleep', side_effect=AssertionError('should not sleep')):
            self.assertEqual(recording.merge_watch('session:gone'), 0)

    def test_start_watcher_spawns_detached_worker_once_per_key(self):
        import fcntl
        spawn = Mock()
        spawn.return_value.pid = 1234
        job = {'id': 'a' * 32, 'phase': 'pending_merge', 'net_session': 'sess',
               'created': '2026-12-14T22:00:00+07:00'}
        with patch.object(recording.subprocess, 'Popen', spawn):
            self.assertEqual(recording.start_merge_watcher(job), 1234)
            args = spawn.call_args.args[0]
            self.assertEqual(args[-2:], ['_merge-watch', 'session:sess'])
            with (self.logs / 'session-sess-merge-watch.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertIsNone(recording.start_merge_watcher(job))
        self.assertEqual(spawn.call_count, 1)


class UploadLockTests(UploadFixture):
    def test_processing_poll_does_not_hold_the_upload_lock(self):
        import fcntl
        import threading
        job = {'id': self.session, 'kind': 'merge', 'phase': 'processing',
               'video_id': 'abc', 'title': 'x', 'created': '2026-12-11T21:00:00+07:00'}
        self.write(job)
        entered = threading.Event()
        worker = threading.Thread(target=recording.upload_path,
                                  args=(self.path,), kwargs={'max_wait': 1.5})
        with patch.object(recording, 'upload_one', side_effect=lambda *a, **k: entered.set()):
            worker.start()
            self.assertTrue(entered.wait(2))
            time.sleep(0.2)
            try:
                with (self.root / 'upload-worker.lock').open('a') as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = True
            except BlockingIOError:
                acquired = False
            worker.join(timeout=5)
        self.assertTrue(acquired, 'processing poll kept upload-worker.lock')

    def test_waiting_for_upload_lock_does_not_expire_upload_timeout(self):
        import fcntl
        import threading
        self.write({'id': self.session, 'phase': 'queued', 'file': str(self.root / 'v.mp4')})
        entered = threading.Event()

        def fake_upload(path, run=None):
            entered.set()
            recording.save_json(self.path, {'id': self.session, 'phase': 'uploaded'})

        worker = threading.Thread(target=recording.upload_path, args=(self.path,),
                                  kwargs={'max_wait': 0.6})
        with patch.object(recording, 'upload_one', side_effect=fake_upload):
            with (self.root / 'upload-worker.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                worker.start()
                time.sleep(1.0)
            self.assertTrue(entered.wait(4), 'uploader expired while waiting for upload lock')
            worker.join(timeout=5)
        self.assertFalse(worker.is_alive())


if __name__ == '__main__':
    unittest.main()
