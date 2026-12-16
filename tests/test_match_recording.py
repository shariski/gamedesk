import base64
import json
import io
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch, Mock

import match_recording as match


class MatchStateTests(unittest.TestCase):
    def test_resume_requires_same_foreground_game_and_unfinished_recent_match(self):
        previous={'last_action':'start','recording_id':'a'*32,'game_pid':42,'match_started_at':100}
        info={'game_pid':42,'game_ready':True,'game_foreground':True}
        self.assertEqual(match.resumable_match(previous,info,200,2700),2600)
        for changed in [dict(info,game_pid=43),dict(info,game_foreground=False),dict(info,game_ready=False)]:
            self.assertIsNone(match.resumable_match(previous,changed,200,2700))
        self.assertIsNone(match.resumable_match(dict(previous,last_action='stop'),info,200,2700))
        self.assertIsNone(match.resumable_match(previous,info,2801,2700))
        self.assertIsNone(match.resumable_match(previous,info,90,2700))

    def test_proceed_popup_and_loading_do_not_start_recording(self):
        detector = match.MatchState()
        for now, stage in enumerate(['other', 'matchmaking_success', 'other', 'home_menu', 'other']):
            self.assertIsNone(detector.observe(stage, now))
        self.assertFalse(detector.active)

    def test_intro_starts_once_and_half_time_pause_and_replays_stay_in_same_match(self):
        detector = match.MatchState()
        self.assertEqual(detector.observe('opponent_intro', 10), ('start', 'opponent_intro'))
        for now, stage in [(11, 'opponent_intro'), (15, 'formation'), (20, 'other'), (400, 'half_time'), (450, 'pause'), (500, 'replay')]:
            self.assertIsNone(detector.observe(stage, now))
        self.assertTrue(detector.active)

    def test_result_tail_survives_other_screens_and_stops_once(self):
        detector = match.MatchState(tail_seconds=6)
        detector.observe('opponent_intro', 0)
        self.assertIsNone(detector.observe('post_match', 600))
        self.assertIsNone(detector.observe('other', 603))
        self.assertEqual(detector.observe('other', 606), ('stop', 'full_time'))
        self.assertIsNone(detector.observe('post_match', 609))

    def test_menu_fallback_requires_persistence_and_allows_next_match(self):
        detector = match.MatchState()
        detector.observe('opponent_intro', 0)
        self.assertIsNone(detector.observe('home_menu', 300))
        self.assertIsNone(detector.observe('other', 300.5))
        self.assertIsNone(detector.observe('league_menu', 302))
        self.assertEqual(detector.observe('league_menu', 303), ('stop', 'returned_to_menu'))
        self.assertEqual(detector.observe('opponent_intro', 340), ('start', 'opponent_intro'))

    def test_duration_cap_stops_even_if_no_end_screen_is_recognized(self):
        detector = match.MatchState(max_seconds=60)
        detector.observe('opponent_intro', 0)
        self.assertEqual(detector.observe('other', 60), ('stop', 'duration_limit'))


class ClassifierTests(unittest.TestCase):
    def test_black_and_solid_frames_do_not_match_any_screen(self):
        classifier = match.Classifier()
        for brightness in (0, 30, 128, 255):
            self.assertEqual(classifier.classify(bytes([brightness])*(320*180)), 'other')

    def test_rejects_invalid_frame_length(self):
        with self.assertRaises(ValueError):
            match.Classifier().classify(b'partial')

    def test_all_anchors_are_required_and_changing_regions_are_ignored(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)/'pattern.json'
            path.write_text(json.dumps({'width':4, 'height':2, 'patterns':[
                {'name':'opponent_intro','min_correlation':.9,'max_error':10,'patches':[
                    {'rect':[0,0,2,1],'gray':base64.b64encode(bytes([0,200])).decode()},
                    {'rect':[2,1,4,2],'gray':base64.b64encode(bytes([150,50])).decode()}]}]}))
            classifier = match.Classifier(path)
            self.assertEqual(classifier.classify(bytes([0,200,8,9,10,11,150,50])), 'opponent_intro')
            self.assertEqual(classifier.classify(bytes([0,200,80,90,100,110,150,50])), 'opponent_intro')
            self.assertEqual(classifier.classify(bytes([0,200,8,9,10,11,50,150])), 'other')

    def test_watch_ssh_uses_only_validated_recording_session(self):
        with patch.object(match.recording, 'config', return_value={'ssh_host':'lenovo'}):
            self.assertTrue(match.ssh_command('a'*32)[-1].endswith('watch '+'a'*32))
            with self.assertRaises(ValueError):
                match.ssh_command('bad;session')


class WatcherRoutingTests(unittest.TestCase):
    def test_suspension_rejects_enabling_pilot_without_changing_configuration(self):
        with patch.object(match.recording,'config',return_value={'recording_suspended_reason':'Online gameplay lags'}), \
             patch.object(match,'save_json') as save,patch.object(match.sys,'stderr',new=io.StringIO()):
            self.assertEqual(match.main(['enable','--pilot']),1)
        save.assert_not_called()

    def test_pilot_stops_automation_after_one_owned_match(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            frame={'timestamp_ms':int(time.time()*1000),'game_pid':42,'gray':base64.b64encode(b'pixels').decode()}
            source=Mock(stdout=io.BytesIO((json.dumps(frame)+'\n').encode()*2))
            source.poll.return_value=0
            classifier=Mock();classifier.classify.side_effect=['opponent_intro','post_match']
            owned={'id':'owned','phase':'recording'}
            with patch.object(match.recording,'DIRECTORY',root),patch.object(match,'STATE',root/'watch.json'), \
                 patch.object(match.recording,'CONFIG',root/'config.json'), \
                 patch.object(match.recording,'config',return_value={'backend':'sunshine','match_auto':True,'pilot_one_match':True}), \
                 patch.object(match.recording,'broker_state',return_value={'game_ready':True,'game_foreground':True,'game_pid':42}), \
                 patch.object(match,'Classifier',return_value=classifier), \
                 patch.object(match,'MatchState',return_value=match.MatchState(tail_seconds=0)), \
                 patch('sunshine_backend.observer_command',return_value=['observer']), \
                 patch('sunshine_backend.stop_viewer') as stop_viewer, \
                 patch.object(match.signal,'signal'),patch.object(match.subprocess,'Popen',side_effect=[Mock(),source]), \
                 patch.object(match.recording,'live_state',side_effect=[{},owned]), \
                 patch.object(match.recording,'start_recording',return_value=owned) as start, \
                 patch.object(match.recording,'stop_recording') as stop:
                match.worker('a'*32)
            start.assert_called_once_with(automatic=True)
            stop.assert_called_once_with(wait=False,manual=False)
            stop_viewer.assert_called_once_with()
            cfg=json.loads((root/'config.json').read_text())
            self.assertFalse(cfg['match_auto']);self.assertFalse(cfg['pilot_one_match'])
            self.assertTrue(json.loads((root/'watch.json').read_text())['pilot_completed'])

    def test_restart_adopts_owned_capture_and_finishes_it_without_starting_another(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);old='b'*32
            (root/'match-context.json').write_text(json.dumps({'last_action':'start','recording_id':old,
                'game_pid':42,'match_started_at':time.time()-60}))
            frame={'timestamp_ms':int(time.time()*1000),'game_pid':42,'gray':base64.b64encode(b'pixels').decode()}
            source=Mock(stdout=io.BytesIO((json.dumps(frame)+'\n').encode()*2));source.wait.return_value=0;source.poll.return_value=0
            classifier=Mock();classifier.classify.side_effect=['other','post_match']
            owned={'id':old,'phase':'recording','automatic':True}
            with patch.object(match.recording,'DIRECTORY',root),patch.object(match,'STATE',root/'watch.json'), \
                 patch.object(match.recording,'config',return_value={'backend':'sunshine'}), \
                 patch.object(match.recording,'broker_state',return_value={'game_ready':True,'game_foreground':True,'game_pid':42}), \
                 patch.object(match,'Classifier',return_value=classifier), \
                 patch.object(match,'MatchState',return_value=match.MatchState(tail_seconds=0)), \
                 patch('sunshine_backend.observer_command',return_value=['observer']), \
                 patch.object(match.signal,'signal'),patch.object(match.subprocess,'Popen',side_effect=[Mock(),source]), \
                 patch.object(match.recording,'live_state',return_value=owned), \
                 patch.object(match.recording,'start_recording') as start,patch.object(match.recording,'stop_recording') as stop:
                match.worker('a'*32)
            start.assert_not_called();stop.assert_called_once_with(wait=False,manual=False)
            self.assertEqual(json.loads((root/'match-context.json').read_text())['last_action'],'stop')

    def test_ui_observations_start_and_stop_owned_recording_without_manual_suppression(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            frames = [{'timestamp_ms':int(time.time()*1000),'game_pid':42,'gray':base64.b64encode(b'pixels').decode()}]*2
            source = Mock(stdout=io.BytesIO(b''.join(json.dumps(f).encode()+b'\n' for f in frames)))
            source.wait.return_value = 0
            source.poll.return_value = 0
            classifier = Mock()
            classifier.classify.side_effect = ['opponent_intro','post_match']
            detector = match.MatchState(tail_seconds=0)
            owned = {'id':'owned-recording','phase':'recording','automatic':True}
            with patch.object(match.recording, 'DIRECTORY', root), patch.object(match, 'STATE', root/'state.json'), \
                 patch.object(match.recording, 'config', return_value={}), \
                 patch.object(match, 'Classifier', return_value=classifier), \
                 patch.object(match, 'MatchState', return_value=detector), \
                 patch.object(match, 'ssh_command', return_value=['ssh','lenovo']), \
                 patch.object(match.signal, 'signal'), \
                 patch.object(match.subprocess, 'Popen', side_effect=[Mock(),source]), \
                 patch.object(match.recording, 'live_state', side_effect=[{},owned]), \
                 patch.object(match.recording, 'start_recording', return_value=owned) as start, \
                 patch.object(match.recording, 'stop_recording') as stop:
                match.worker('a'*32)
            start.assert_called_once_with(automatic=True)
            stop.assert_called_once_with(wait=False, manual=False)
            saved = json.loads((root/'state.json').read_text())
            self.assertEqual(saved['matches_started'],1)
            self.assertEqual(saved['reason'],'full_time')
            self.assertEqual(saved['phase'],'stopped')


if __name__ == '__main__':
    unittest.main()
