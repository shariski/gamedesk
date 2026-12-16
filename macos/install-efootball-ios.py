#!/usr/bin/env python3
"""Install the optional iPhone capture bridge in a private, isolated environment."""
from pathlib import Path
import subprocess
import sys
import venv


def main():
    destination = Path.home() / 'Library/Application Support/eFootball Net/ios-support'
    if not (destination / 'bin/python3').exists():
        venv.EnvBuilder(with_pip=True).create(destination)
    subprocess.run([str(destination / 'bin/python3'), '-m', 'pip', 'install',
                    '--disable-pip-version-check', 'pymobiledevice3==11.56.0'], check=True)
    print(f'iPhone support installed: {destination}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
