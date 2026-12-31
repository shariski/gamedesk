#!/usr/bin/env python3
"""Build and install the standalone utility in the user's Applications folder."""
import argparse
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
APP = Path.home() / 'Applications/eFootball Net.app'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--open', action='store_true')
    parser.add_argument('--stage', type=Path, help='Build a signed app here without replacing the running installation.')
    args = parser.parse_args()
    destination = args.stage.expanduser().resolve() if args.stage else APP
    executable_source = ROOT / 'efootball-net'
    cli = Path.home() / '.local/bin/efootball-net'
    if cli.is_symlink():
        if cli.resolve() != executable_source:
            raise RuntimeError(f'The CLI points to a different location: {cli}')
    elif cli.exists():
        raise RuntimeError(f'The existing CLI was not replaced: {cli}')
    processes = subprocess.run(['/bin/ps', '-axo', 'comm='], capture_output=True, text=True, check=True)
    if str(destination / 'Contents/MacOS/eFootballNet') in processes.stdout.splitlines():
        raise RuntimeError('Close eFootball Net before reinstalling it.')
    with tempfile.TemporaryDirectory(prefix='efootball-net-build-') as temporary:
        app = Path(temporary) / APP.name
        contents = app / 'Contents'
        executable = contents / 'MacOS/eFootballNet'
        resources = contents / 'Resources'
        executable.parent.mkdir(parents=True)
        resources.mkdir()
        subprocess.run(['/usr/bin/xcrun', 'swiftc', '-parse-as-library', '-O',
                        '-framework', 'AppKit', '-framework', 'SwiftUI', '-framework', 'Charts',
                        str(ROOT / 'macos/efootball-net.swift'), str(ROOT / 'macos/efootball-history.swift'),
                        str(ROOT / 'macos/efootball-chart-brush.swift'),
                        str(ROOT / 'macos/efootball-comparison.swift'),
                        str(ROOT / 'macos/efootball-insights.swift'),
                        str(ROOT / 'macos/efootball-mobile.swift'),
                        str(ROOT / 'macos/efootball-controller.swift'),
                        str(ROOT / 'macos/efootball-clip-button.swift'),
                        str(ROOT / 'macos/efootball-clip-feedback.swift'),
                        str(ROOT / 'macos/efootball-drill.swift'),
                        '-o', str(executable)], check=True)
        shutil.copytree(ROOT / 'efootball_net', resources / 'efootball_net',
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        shutil.copytree(ROOT / 'macos/clip-sounds', resources / 'clip-sounds')
        info = {'CFBundleName': 'eFootball Net', 'CFBundleDisplayName': 'eFootball Net',
                'CFBundleIdentifier': 'local.efootball-net.monitor',
                'CFBundleVersion': '22', 'CFBundleShortVersionString': '0.8.3',
                'CFBundleExecutable': 'eFootballNet', 'CFBundlePackageType': 'APPL',
                'LSMinimumSystemVersion': '14.0', 'NSHighResolutionCapable': True,
                'EFootballNetPython': sys.executable,
                'NSAppleEventsUsageDescription': 'Enable observation of eFootball packet headers with macOS permission.'}
        (contents / 'Info.plist').write_bytes(plistlib.dumps(info))
        subprocess.run(['/usr/bin/codesign', '--force', '--deep', '--sign', '-', str(app)], check=True)
        destination.parent.mkdir(parents=True, exist_ok=True)
        staged = destination.with_name(destination.stem + '.new.app')
        if staged.exists():
            shutil.rmtree(staged)
        shutil.copytree(app, staged)
        backup = destination.with_name(destination.stem + '.previous.app')
        if destination.exists():
            if backup.exists():
                shutil.rmtree(backup)
            destination.rename(backup)
        staged.rename(destination)
        if not args.stage:
            executable_source.chmod(0o755)
        if not args.stage and not cli.is_symlink():
            cli.parent.mkdir(parents=True, exist_ok=True)
            cli.symlink_to(executable_source)
        print(destination)
        if not args.stage:
            print(cli)
    if args.open:
        subprocess.run(['/usr/bin/open', str(destination)], check=True)


if __name__ == '__main__':
    main()
