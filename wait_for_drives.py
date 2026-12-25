#!/usr/bin/env python3
"""Hold LinuxCNC startup until every EtherCAT device is on the bus.

The servo drives are powered from the front panel power button, so they may be
off when LinuxCNC starts. benchman.hal runs this with "loadusr -w" before
loading lcec. Exit status 0 = all devices present, 1 = the user cancelled.
"""

import os
import subprocess
import sys
import time

CONF = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                    "ethercat-conf.xml")
POLL_MS = 500
# after waiting, all devices must stay present this long (drives still booting)
SETTLE_S = 3.0


def expected_count(path=CONF):
    """Number of devices listed in the lcec configuration."""
    import xml.etree.ElementTree as ET
    return len(ET.parse(path).getroot().findall("./master/slave"))


def found_count():
    """Return (devices on the bus, error message or None)."""
    try:
        r = subprocess.run(["ethercat", "slaves"], capture_output=True,
                           text=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as e:
        return 0, str(e)
    if r.returncode != 0:
        return 0, r.stderr.strip() or "'ethercat slaves' failed"
    return len([x for x in r.stdout.splitlines() if x.strip()]), None


def message(found, expected, error):
    if error:
        return "Cannot read the EtherCAT bus:\n%s" % error
    if found >= expected:
        return "All devices found. Starting..."
    return ("Servo drives not found.\n\n"
            "Press the front panel power button.\n\n"
            "%d of %d EtherCAT devices found." % (found, expected))


def wait_in_window(expected):
    import tkinter as tk
    root = tk.Tk()
    root.title("Waiting for servo drives")
    root.attributes("-topmost", True)
    label = tk.Label(root, width=44, height=7, font=("TkDefaultFont", 14))
    label.pack(padx=12, pady=8)
    status = [1]          # cancelled unless the drives show up
    present_since = [None]

    def poll():
        found, error = found_count()
        label.config(text=message(found, expected, error))
        if not error and found >= expected:
            if present_since[0] is None:
                present_since[0] = time.monotonic()
            elif time.monotonic() - present_since[0] >= SETTLE_S:
                status[0] = 0
                root.destroy()
                return
        else:
            present_since[0] = None
        root.after(POLL_MS, poll)

    tk.Button(root, text="Cancel startup", width=18, height=2,
              command=root.destroy).pack(pady=(0, 12))
    poll()
    root.mainloop()
    return status[0]


def main():
    expected = expected_count()
    found, error = found_count()
    if not error and found >= expected:
        return 0          # normal start: no window, no delay
    print("wait_for_drives: " + message(found, expected, error))
    return wait_in_window(expected)


if __name__ == "__main__":
    sys.exit(main())
