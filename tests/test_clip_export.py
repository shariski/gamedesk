import datetime as dt
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import recording
import recording_merge
from clip_export import clip_output_path, clip_settings, export_clips_for_job, ffmpeg_clip_command, marker_window
from sunshine_backend import raw_job

TZ = dt.timezone(dt.timedelta(hours=7))


class JobRecordingStartTests(unittest.TestCase):
    def test_raw_job_copies_recording_started_at(self):
        with tempfile.TemporaryDirectory() as folder:
            raw = Path(folder) / 'r.mp4'
            raw.write_bytes(b'x')
            state = {'id': 'a' * 32, 'final_file': str(Path(folder) / 'f.mp4'),
                     'raw_file': str(raw), 'duration': 10.0,
                     'started': '2026-12-31T10:00:00+07:00',
                     'recording_started_at': 1798765205.25}
            with patch('sunshine_backend.digest', return_value='x'):
                job = raw_job(state)
            self.assertEqual(job['recording_started_at'], 1798765205.25)


class RecordingEventTests(unittest.TestCase):
    def test_recording_event_persists_started_at_and_pacing(self):
        from local_backend import apply_recording_event
        state = {'phase': 'starting'}
        event = {'phase': 'recording', 'started_at': 1798765205.25,
                 'capture_pid': 123, 'pacing': 'capped',
                 'display_refresh_rates': [60], 'capture_interval_seconds': 0.016}
        apply_recording_event(state, event)
        self.assertEqual(state['phase'], 'recording')
        self.assertTrue(state['capture_started'])
        self.assertEqual(state['recording_started_at'], 1798765205.25)
        self.assertEqual(state['capture_pid'], 123)
        self.assertEqual(state['capture_pacing'], 'capped')
        self.assertEqual(state['capture_interval_seconds'], 0.016)

    def test_recording_event_without_valid_started_at_omits_field(self):
        from local_backend import apply_recording_event
        state = {'phase': 'starting'}
        apply_recording_event(state, {'phase': 'recording', 'started_at': 0})
        self.assertEqual(state['phase'], 'recording')
        self.assertNotIn('recording_started_at', state)


class ClipMathTests(unittest.TestCase):
    def test_defaults_and_invalid_config(self):
        self.assertEqual(clip_settings({}), (60.0, 10.0))
        self.assertEqual(clip_settings({'clip_before_seconds': 45, 'clip_after_seconds': 5}), (45.0, 5.0))
        self.assertEqual(clip_settings({'clip_before_seconds': -1, 'clip_after_seconds': 'x'}), (60.0, 10.0))
        self.assertEqual(clip_settings({'clip_before_seconds': float('nan'), 'clip_after_seconds': True}), (60.0, 10.0))

    def test_window_clamps_to_recording_bounds(self):
        self.assertEqual(marker_window(1000, 970, 100, 60, 10), (0.0, 40.0))
        self.assertEqual(marker_window(1000, 900, 100, 60, 10), (40.0, 100.0))
        self.assertIsNone(marker_window(850, 900, 100, 60, 10))
        self.assertIsNone(marker_window(1001, 900, 100, 60, 10))
        self.assertIsNone(marker_window(900, 900, 0, 60, 10))

    def test_output_names_are_unique_and_safe(self):
        ts = dt.datetime(2026, 12, 31, 12, 0, tzinfo=TZ).timestamp()
        p = clip_output_path(Path('/tmp/clips'), '20261231-120000-abcdef', ts, 0, local_tz=TZ)
        self.assertEqual(p.name, '20261231-120000-abcdef-20261231-120000-0.mp4')
        self.assertNotEqual(p, clip_output_path(Path('/tmp/clips'), '20261231-120000-abcdef', ts, 1, local_tz=TZ))
        safe = clip_output_path(Path('/tmp/clips'), '../evil/session', ts, 0, local_tz=TZ)
        self.assertEqual(safe.parent, Path('/tmp/clips'))
        self.assertNotIn('..', safe.name)
        self.assertNotIn('/', safe.name)


class ClipExportTests(unittest.TestCase):
    class Runner:
        def __init__(self, fail=False):
            self.calls = []
            self.fail = fail

        def __call__(self, command, **kwargs):
            self.calls.append((command, kwargs))
            if self.fail:
                return SimpleNamespace(returncode=1, stderr='ffmpeg failed')
            Path(command[-1]).write_bytes(b'clip-bytes')
            return SimpleNamespace(returncode=0, stderr='')

    def setup_case(self, folder):
        root = Path(folder) / 'recordings'
        session_root = Path(folder) / 'sessions'
        session = '20261231-120000-abcdef'
        session_dir = session_root / session
        session_dir.mkdir(parents=True)
        (session_dir / 'summary.json').write_text(json.dumps({'markers': [
            {'at': 1030.0, 'label': 'Clip', 'source': 'controller'},
            {'at': 1050.0, 'label': 'Felt lag'},
            {'at': 1200.0, 'label': 'Clip'},
            {'at': 1090.0, 'label': 'Clip'},
            {'at': 900.0, 'label': 'Clip'},
        ]}))
        source = root / 'match.capture.mp4'
        root.mkdir()
        source.write_bytes(b'source-video')
        job = {'id': 'a' * 32, 'net_session': session, 'raw_file': str(source), 'file': str(root / 'match.mp4'),
               'duration': 120.0, 'recording_started_at': 1000.0,
               'created': '2026-12-31T12:00:00+07:00'}
        cfg = {'recordings_directory': str(root)}
        return root, session_root, session, source, job, cfg

    def test_exports_only_eligible_clip_markers(self):
        with tempfile.TemporaryDirectory() as folder:
            root, session_root, session, source, job, cfg = self.setup_case(folder)
            runner = self.Runner()
            notes = []
            result = export_clips_for_job(job, cfg=cfg, session_root=session_root,
                                          runner=runner, notify=notes.append)
            self.assertEqual(result['status'], 'done')
            self.assertEqual([c['start'] for c in result['clips']], [0.0, 30.0])
            self.assertEqual([c['end'] for c in result['clips']], [40.0, 100.0])
            self.assertEqual(len(result['clips']), 2)
            self.assertTrue(all(Path(c['path']).exists() for c in result['clips']))
            self.assertTrue(all(Path(c['path']).parent == root / 'Clips' for c in result['clips']))
            self.assertEqual(source.read_bytes(), b'source-video')
            self.assertEqual(len(notes), 1)
            self.assertIn('2 clips saved', notes[0])
            cmd = runner.calls[0][0]
            for flag in ('-ss', '-t', 'libx264'):
                self.assertIn(flag, cmd)
            self.assertFalse(any((root / 'uploads').glob('*')) if (root / 'uploads').exists() else False)

    def test_missing_session_or_markers_is_skipped(self):
        with tempfile.TemporaryDirectory() as folder:
            root, session_root, session, source, job, cfg = self.setup_case(folder)
            session_dir = session_root / session
            (session_dir / 'summary.json').write_text(json.dumps({'markers': [{'at': 1030.0, 'label': 'Felt lag'}]}))
            result = export_clips_for_job(job, cfg=cfg, session_root=session_root, runner=self.Runner(), notify=lambda _: None)
            self.assertEqual(result['status'], 'skipped')
            self.assertEqual(result['clips'], [])
            job['net_session'] = 'missing-session'
            result = export_clips_for_job(job, cfg=cfg, session_root=session_root, runner=self.Runner(), notify=lambda _: None)
            self.assertEqual(result['status'], 'skipped')

    def test_runner_failure_leaves_no_final_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root, session_root, session, source, job, cfg = self.setup_case(folder)
            result = export_clips_for_job(job, cfg=cfg, session_root=session_root,
                                          runner=self.Runner(fail=True), notify=lambda _: None)
            self.assertEqual(result['status'], 'error')
            self.assertEqual(len(result['errors']), 2)
            self.assertEqual(list((root / 'Clips').glob('*.mp4')), [])
            self.assertEqual(list((root / 'Clips').glob('*.tmp.mp4')), [])
            self.assertEqual(source.read_bytes(), b'source-video')

    def test_existing_destination_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            root, session_root, session, source, job, cfg = self.setup_case(folder)
            clips = root / 'Clips'
            clips.mkdir()
            ts = 1030.0
            expected = clip_output_path(clips, job['net_session'], ts, 0, local_tz=TZ)
            expected.write_bytes(b'old-clip')
            expected_90 = clip_output_path(clips, job['net_session'], 1090.0, 2, local_tz=TZ)
            expected_90.write_bytes(b'old-clip-2')
            runner = self.Runner()
            result = export_clips_for_job(job, cfg=cfg, session_root=session_root,
                                          runner=runner, notify=lambda _: None)
            self.assertEqual(result['status'], 'skipped')
            self.assertEqual(runner.calls, [])
            self.assertEqual(expected.read_bytes(), b'old-clip')
            self.assertEqual(expected_90.read_bytes(), b'old-clip-2')

    def test_missing_started_at_falls_back_to_created(self):
        with tempfile.TemporaryDirectory() as folder:
            root, session_root, session, source, job, cfg = self.setup_case(folder)
            job.pop('recording_started_at')
            created = dt.datetime(2026, 12, 31, 12, 0, tzinfo=TZ)
            job['created'] = created.isoformat()
            start = created.timestamp()
            (session_root / session / 'summary.json').write_text(json.dumps({'markers': [
                {'at': start + 30.0, 'label': 'Clip'},
                {'at': start + 90.0, 'label': 'Clip'},
            ]}))
            runner = self.Runner()
            result = export_clips_for_job(job, cfg=cfg, session_root=session_root,
                                          runner=runner, notify=lambda _: None)
            self.assertEqual(result['status'], 'done')
            self.assertEqual([c['start'] for c in result['clips']], [0.0, 30.0])

    def test_ffmpeg_command_has_exact_flags(self):
        cmd = ffmpeg_clip_command(Path('/a.mp4'), Path('/b.tmp.mp4'), 12.5, 70.0)
        self.assertEqual(cmd[0], '/opt/homebrew/bin/ffmpeg')
        self.assertIn('-ss', cmd); self.assertEqual(cmd[cmd.index('-ss') + 1], '12.500')
        self.assertIn('-t', cmd); self.assertEqual(cmd[cmd.index('-t') + 1], '70.000')
        self.assertIn('libx264', cmd)
        self.assertIn('+faststart', cmd)

    def test_clip_export_never_writes_upload_queue_and_merge_sees_only_jobs(self):
        with tempfile.TemporaryDirectory() as folder:
            root, session_root, session, source, job, cfg = self.setup_case(folder)
            queue = root / 'uploads'
            queue.mkdir()
            with patch.object(recording, 'QUEUE', queue):
                result = export_clips_for_job(job, cfg=cfg, session_root=session_root,
                                              runner=self.Runner(), notify=lambda _: None)
            self.assertEqual(result['status'], 'done')
            self.assertEqual(list(queue.glob('*')), [])
            self.assertTrue(all(Path(c['path']).parent == root / 'Clips' for c in result['clips']))
            merge_job = {'id': job['id'], 'net_session': session, 'phase': 'queued',
                         'created': job['created'], 'file': job['file']}
            groups = recording_merge.group_jobs([merge_job], root=session_root)
            self.assertEqual(len(groups), 1)
            self.assertEqual(len(groups[0]['members']), 1)
            self.assertEqual(groups[0]['members'][0]['id'], job['id'])
            self.assertNotIn('Clips', ' '.join(str(m.get('file')) for m in groups[0]['members']))

    def test_uploaded_job_deletion_never_touches_clips_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root, session_root, session, source, job, cfg = self.setup_case(folder)
            queue = root / 'uploads'
            queue.mkdir()
            member_id = 'd' * 32
            recording.save_json(queue / (member_id + '.json'), {
                'id': member_id, 'file': str(source), 'raw_file': str(source),
                'size': source.stat().st_size, 'sha256': hashlib.sha256(source.read_bytes()).hexdigest()})
            clip_dir = root / 'Clips'
            clip_dir.mkdir()
            clip = clip_dir / 'kept-clip.mp4'
            clip.write_bytes(b'clip')
            recording_merge.delete_members({'members': [{'id': member_id}]},
                                           queue=queue, directory=root)
            self.assertFalse(source.exists())
            self.assertEqual(clip.read_bytes(), b'clip')
