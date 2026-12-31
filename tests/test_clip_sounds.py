import struct
import unittest
import wave
from pathlib import Path

SOUNDS = Path(__file__).resolve().parents[1] / 'macos' / 'clip-sounds'


class ClipSoundAssetTests(unittest.TestCase):
    def test_expected_wav_files_are_valid_and_audible(self):
        expected = {
            'clip_marked.wav': (0.85, 0.7),
            'clip_cooldown.wav': (0.32, 0.45),
            'clip_no_session.wav': (0.45, 0.5),
        }
        for name, (duration, minimum_peak) in expected.items():
            with self.subTest(name=name):
                path = SOUNDS / name
                self.assertTrue(path.is_file(), path)
                with wave.open(str(path), 'rb') as wav:
                    self.assertEqual(wav.getnchannels(), 2)
                    self.assertEqual(wav.getframerate(), 44100)
                    self.assertEqual(wav.getsampwidth(), 2)
                    actual = wav.getnframes() / wav.getframerate()
                    self.assertAlmostEqual(actual, duration, places=2)
                    frames = wav.readframes(wav.getnframes())
                samples = struct.unpack(f'<{len(frames) // 2}h', frames)
                peak = max(abs(sample) for sample in samples) / 32767
                self.assertGreaterEqual(peak, minimum_peak)
                self.assertLessEqual(peak, 1.0)

    def test_installer_copies_clip_sounds_into_app_resources(self):
        source = (Path(__file__).resolve().parents[1] / 'macos' / 'install-efootball-net.py').read_text()
        self.assertIn("macos/clip-sounds", source)
        self.assertIn("clip-sounds", source)
