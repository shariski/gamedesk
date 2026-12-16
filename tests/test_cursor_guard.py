import importlib.util
from pathlib import Path
import unittest

path = Path(__file__).parents[1] / 'macos/install-cursor-guard.py'
spec = importlib.util.spec_from_file_location('cursor_guard_install', path)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class CursorGuardSettingsTests(unittest.TestCase):
    def setUp(self):
        self.config = ('[computer_lenovo]\nmodifierCtrl=super\nmodifierSuper=ctrl\n\n'
                       '[core]\ncoreMode=2\ninterface=100.118.145.10\n\n'
                       '[security]\ntlsEnabled=false\n\n'
                       '[server]\nclipboardSize=32\nenableClipboard=true\n')

    def test_install_preserves_transport_modifiers_and_clipboard(self):
        updated = guard.core_settings(self.config)
        self.assertIn('enterCommand=' + str(guard.BINARY) + ' mac', updated)
        self.assertIn('exitCommand=' + str(guard.BINARY) + ' client', updated)
        self.assertEqual(updated.split('[core]')[0], self.config.split('[core]')[0])
        self.assertEqual(updated.split('[security]')[1], self.config.split('[security]')[1])
        self.assertIn('interface=100.118.145.10', updated)

    def test_repeat_install_does_not_duplicate_hooks(self):
        updated = guard.core_settings(guard.core_settings(self.config))
        self.assertEqual(updated.count('enterCommand='), 1)
        self.assertEqual(updated.count('exitCommand='), 1)

    def test_existing_user_command_is_not_overwritten(self):
        config = self.config.replace('[core]\n', '[core]\nexitCommand=my-existing-command\n')
        with self.assertRaisesRegex(RuntimeError, 'custom exitCommand'):
            guard.core_settings(config)

    def test_uninstall_removes_only_own_hooks(self):
        updated = guard.core_settings(guard.core_settings(self.config), remove=True)
        self.assertNotIn('enterCommand=', updated)
        self.assertNotIn('exitCommand=', updated)
        self.assertIn('interface=100.118.145.10', updated)
        self.assertIn('clipboardSize=32', updated)
        self.assertIn('modifierSuper=ctrl', updated)


if __name__ == '__main__':
    unittest.main()
