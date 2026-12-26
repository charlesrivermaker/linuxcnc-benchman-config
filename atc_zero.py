#!/usr/bin/env python3
"""Jog the tool carousel and zero it at pocket 1.

Run while LinuxCNC is running, from a shell with the RIP environment:
    python3 atc_zero.py
The carousel moves only when the HAL interlocks allow it (machine on, carousel
out, spindle off, nothing else moving).
"""

import os
import re
import subprocess
import tkinter as tk
from tkinter import messagebox

INI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "benchman.ini")

# pockets; 1 pocket = 30 degrees of carousel
STEPS = [1.0, 0.1, 0.01, 0.002]


def halcmd(*args):
    return subprocess.run(("halcmd",) + args, capture_output=True, text=True,
                          check=True, timeout=5).stdout


def read_pins():
    """Return {pin name without 'atc-index.': value string}."""
    pins = {}
    for line in halcmd("show", "pin", "atc-index").splitlines():
        f = line.split()
        if len(f) >= 5 and f[4].startswith("atc-index."):
            pins[f[4][len("atc-index."):]] = f[3]
    return pins


def jog(distance):
    try:
        halcmd("setp", "atc-index.jog-distance", "%.4f" % distance)
        halcmd("setp", "atc-index.jog", "1")
        halcmd("setp", "atc-index.jog", "0")
    except (OSError, subprocess.SubprocessError) as e:
        messagebox.showerror("Jog failed", str(e))


def write_offset(path, value):
    """Replace POCKET_OFFSET in the INI file, leaving everything else alone."""
    with open(path, newline="") as f:
        text = f.read()
    text, count = re.subn(r"(?m)^(POCKET_OFFSET[ \t]*=[ \t]*)[^\r\n]*",
                          lambda m: m.group(1) + "%.4f" % value, text)
    if count != 1:
        raise ValueError("expected one POCKET_OFFSET line in " + path)
    with open(path, "w", newline="") as f:
        f.write(text)


def configured_offset(path):
    with open(path) as f:
        m = re.search(r"(?m)^POCKET_OFFSET[ \t]*=[ \t]*(\S+)", f.read())
    if not m:
        raise ValueError("no POCKET_OFFSET line in " + path)
    return float(m.group(1))


def finish_zero(root, button, polls=0):
    """Wait for the drive to finish, then check that it really reads zero."""
    try:
        pins = read_pins()
        if pins.get("zeroing") == "TRUE" and polls < 40:
            root.after(250, finish_zero, root, button, polls + 1)
            return
        button.config(state="normal")
        if pins.get("zeroing") != "FALSE" or abs(float(pins["pos-fb"])) > 0.01:
            messagebox.showerror(
                "Not zeroed", "The drive did not zero. Position reads %s."
                % pins.get("pos-fb", "?"))
            return
        # pocket 1 is now position 0, so no offset is wanted
        if configured_offset(INI) != 0.0:
            write_offset(INI, 0.0)
        halcmd("setp", "atc-index.pocket-offset", "0")
        messagebox.showinfo("Done", "This position is now zero (pocket 1).")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
        button.config(state="normal")
        messagebox.showerror("Not zeroed", str(e))


def set_zero(root, button):
    try:
        pins = read_pins()
        if pins.get("idle") != "TRUE" or pins.get("op-enabled") != "TRUE":
            messagebox.showwarning(
                "Not set", "The carousel drive must be enabled and stopped.")
            return
        if pins.get("allow") != "TRUE" or pins.get("permit") != "TRUE":
            messagebox.showwarning("Not set", "Blocked by an interlock.")
            return
        if not messagebox.askyesno(
                "Zero at pocket 1",
                "Is pocket 1 at the tool change position?\n\n"
                "The drive will call this position zero."):
            return
        button.config(state="disabled")
        halcmd("setp", "atc-index.zero", "1")
        halcmd("setp", "atc-index.zero", "0")
        root.after(250, finish_zero, root, button)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
        messagebox.showerror("Not set", str(e))


def status_text(pins):
    if pins.get("op-enabled") != "TRUE":
        state = "drive not enabled (is the machine on?)"
    elif pins.get("zeroing") == "TRUE":
        state = "zeroing"
    elif pins.get("idle") != "TRUE":
        state = "moving"
    elif pins.get("permit") != "TRUE":
        state = "blocked: carousel must be out"
    elif pins.get("allow") != "TRUE":
        state = "blocked: interlock (spindle, program or axis motion)"
    else:
        state = "ready"
    return "position %s pockets\nnearest pocket %s\n%s" % (
        pins.get("pos-fb", "?"), pins.get("current-pocket", "?"), state)


def main():
    root = tk.Tk()
    root.title("Carousel zero")

    status = tk.Label(root, width=48, height=3, justify="left", anchor="w")
    status.grid(row=0, column=0, columnspan=2, padx=8, pady=8)

    for row, step in enumerate(STEPS, start=1):
        for col, sign, name in ((0, -1, "-"), (1, 1, "+")):
            tk.Button(root, text="%s %g pocket" % (name, step), width=18,
                      height=2,
                      command=lambda d=sign * step: jog(d)
                      ).grid(row=row, column=col, padx=4, pady=2)

    zero_button = tk.Button(root, text="Zero here (pocket 1)", height=2)
    zero_button.config(command=lambda: set_zero(root, zero_button))
    zero_button.grid(row=len(STEPS) + 1, column=0, columnspan=2, sticky="ew",
                     padx=8, pady=8)

    def refresh():
        try:
            pins = read_pins()
            status.config(text=status_text(pins) if pins
                          else "atc-index not found. Is LinuxCNC running?")
        except (OSError, subprocess.SubprocessError):
            status.config(text="cannot run halcmd. Is LinuxCNC running, and\n"
                               "rip-environment loaded in this shell?")
        root.after(300, refresh)

    refresh()
    root.mainloop()


if __name__ == "__main__":
    main()
