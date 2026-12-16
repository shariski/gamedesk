#!/usr/bin/env python3
"""Repair Bridgeplay's raw Fantech Shooter II USB mapping without Steam Input."""

from datetime import datetime
from pathlib import Path
import argparse
import os
import shutil
import tempfile


USB_GUIDS = (
    "03000000000f00007005000024020000",
    "03000000000f00007005000001000000",
    "03000000000f0000700500001b010000",
    "0300d042000f00007005000024020000",
)
# Raw USB exposes all 14 DS4 buttons, including digital L2/R2 at b6/b7.
# The 0f0d:0162 dongle uses a different order; its mappings must stay intact.
USB_BINDINGS = (
    "a:b1,b:b2,x:b0,y:b3,leftshoulder:b4,rightshoulder:b5,"
    "back:b8,start:b9,leftstick:b10,rightstick:b11,guide:b12,"
    "dpup:h0.1,dpdown:h0.4,dpleft:h0.8,dpright:h0.2,"
    "leftx:a0,lefty:a1,rightx:a2,righty:a5,lefttrigger:a3,righttrigger:a4,"
    "platform:Mac OS X,"
)


def repair_database(original):
    lines = original.splitlines(keepends=True)
    # Remove these entries and their outdated explanation as one bounded block.
    # Preserve every other controller entry and its comments verbatim.
    start = next((i for i, line in enumerate(lines)
                  if line.startswith("# Fantech Shooter II.")), None)
    first_dongle = next((i for i, line in enumerate(lines)
                         if line.startswith("030000000d0f000062010000")), None)
    if start is not None and first_dongle is not None and start < first_dongle:
        lines[start:first_dongle] = [
            "# Fantech Shooter II raw USB (0f00:0570): 14 DS4 buttons.\n",
            "# b6/b7 are digital L2/R2; Select=b8, Start=b9, L3=b10, R3=b11.\n",
            "# The dongle (0f0d:0162) below has a different button order.\n",
        ]
    lines = [line for line in lines if line.split(",", 1)[0].lower() not in USB_GUIDS]
    result = "".join(lines)
    if result and not result.endswith("\n"):
        result += "\n"
    result += "".join(f"{guid},Fantech Shooter II (USB),{USB_BINDINGS}\n"
                      for guid in USB_GUIDS)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=Path.home() /
                        "Library/Application Support/bridgeplay/gamecontrollerdb.txt")
    args = parser.parse_args()
    path = args.database.expanduser()
    original = path.read_text()
    repaired = repair_database(original)
    if repaired == original:
        print("USB mapping already repaired.")
        return
    backup = path.with_name(path.name + datetime.now().strftime(".before-usb-fix-%Y%m%d-%H%M%S-%f"))
    shutil.copy2(path, backup)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(repaired)
        shutil.copymode(path, temporary)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    print(f"Repaired: {path}\nBackup: {backup}")
    print("Restart eFootball after finishing the current match to load the mapping.")


if __name__ == "__main__":
    main()
