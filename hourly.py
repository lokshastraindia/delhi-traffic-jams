#!/usr/bin/env python3
"""Turn the hourly check on or off on this Mac.

  python3 hourly.py start    check once now (about 10 minutes), then every hour
  python3 hourly.py stop     turn the hourly check off
  python3 hourly.py status   say whether it is on
"""
import os
import plistlib
import subprocess
import sys
from pathlib import Path

FOLDER = Path(__file__).resolve().parent
LABEL = "local.hourly-traffic-jams"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
DOMAIN = f"gui/{os.getuid()}"
# caffeinate stops the Mac from dozing off in the middle of a check.
CHECK = ["/usr/bin/caffeinate", "-i", sys.executable, str(FOLDER / "bus_jams.py")]
# macOS won't open a log inside Documents for a background job, so the script
# writes output/log.txt itself and only start-up failures land here.
STARTUP_LOG = Path.home() / "Library" / "Logs" / f"{LABEL}.log"


def job():
    return {
        "Label": LABEL,
        "ProgramArguments": [*CHECK, "--log"],
        "WorkingDirectory": str(FOLDER),
        "StartCalendarInterval": {"Minute": 0},
        "StandardErrorPath": str(STARTUP_LOG),
    }


def launchctl(*args):
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def is_on():
    return launchctl("print", f"{DOMAIN}/{LABEL}").returncode == 0


def start():
    print("Checking once before turning on the hourly schedule. "
          "This takes about 10 minutes...", flush=True)
    if subprocess.run(CHECK).returncode != 0:
        sys.exit("The hourly check was NOT turned on, because of the message above.")
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_bytes(plistlib.dumps(job()))
    launchctl("bootout", f"{DOMAIN}/{LABEL}")
    result = launchctl("bootstrap", DOMAIN, str(PLIST))
    if result.returncode != 0:
        PLIST.unlink()
        sys.exit(f"The Mac refused the hourly schedule: {result.stderr.strip()}")
    print("The hourly check is on. Turn it off with: python3 hourly.py stop")


def stop():
    launchctl("bootout", f"{DOMAIN}/{LABEL}")
    PLIST.unlink(missing_ok=True)
    print("The hourly check is off.")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) == 2 else ""
    if command == "start":
        start()
    elif command == "stop":
        stop()
    elif command == "status":
        print("The hourly check is", "on." if is_on() else "off.")
    else:
        sys.exit(__doc__)
