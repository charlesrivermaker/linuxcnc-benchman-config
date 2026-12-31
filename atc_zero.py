#!/usr/bin/env python3
"""Calibrate the tool carousel: pocket 1 position and tool change height.

Run while LinuxCNC is running, from a shell with the RIP environment:
    python3 atc_zero.py
The carousel turns only when the HAL interlocks allow it (machine on, carousel
out, spindle off, nothing else moving).

Calibration mode also lets the carousel be moved down, up, in and out, and be
turned while it is in, so a tool in the spindle can be lowered into a pocket to
check the alignment, and released there. The carousel is only moved in when it is down and only
raised when it is out. Closing the window leaves it where it is.
"""

import os
import re
import subprocess
import tkinter as tk
from tkinter import messagebox

import linuxcnc

INI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "benchman.ini")

# pockets; 1 pocket = 30 degrees of carousel
STEPS = [1.0, 0.1, 0.01, 0.002]

Z_STEPS = [1.0, 0.1, 0.01, 0.001]   # inches
Z_JOG_SPEED = 0.5                   # inches per second
Z_TOP = 0.0                         # machine coordinate, top of travel
Z_AT_TOP = 0.005                    # this close to the top counts as there
Z_UP_FEED = 60                      # inches per minute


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


def write_value(path, key, value):
    """Replace one numeric setting in the INI file, leaving the rest alone."""
    with open(path, newline="") as f:
        text = f.read()
    text, count = re.subn(r"(?m)^(%s[ \t]*=[ \t]*)[^\r\n]*" % key,
                          lambda m: m.group(1) + "%.4f" % value, text)
    if count != 1:
        raise ValueError("expected one %s line in %s" % (key, path))
    with open(path, "w", newline="") as f:
        f.write(text)


def configured_value(path, key):
    with open(path) as f:
        m = re.search(r"(?m)^%s[ \t]*=[ \t]*(\S+)" % key, f.read())
    if not m:
        raise ValueError("no %s line in %s" % (key, path))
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
        if configured_value(INI, "POCKET_OFFSET") != 0.0:
            write_value(INI, "POCKET_OFFSET", 0.0)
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


def signal(name):
    return halcmd("gets", name).strip() == "TRUE"


def set_signal(name, on):
    halcmd("sets", name, "1" if on else "0")


class Machine:
    """The LinuxCNC side: machine position and Z motion."""

    def __init__(self):
        self.stat = linuxcnc.stat()
        self.command = linuxcnc.command()

    def z(self):
        self.stat.poll()
        return self.stat.actual_position[2]

    def why_z_cannot_move(self):
        """None if Z may be moved from here, otherwise the reason."""
        self.stat.poll()
        if self.stat.task_state != linuxcnc.STATE_ON:
            return "The machine is not on."
        if self.stat.interp_state != linuxcnc.INTERP_IDLE:
            return "A program or MDI command is running."
        if signal("platter-manual-down") or signal("clamp-manual-release"):
            return ("Motion is inhibited: switch off the front panel platter "
                    "and tool release buttons.")
        return None

    def limited(self, distance):
        """Shorten a Z jog so it ends inside the limits; 0 if already there.

        LinuxCNC does not apply soft limits to an axis that has not been homed.
        """
        z = self.z()
        axis = self.stat.axis[2]
        if distance > 0:
            return max(0.0, min(distance, axis["max_position_limit"] - z))
        return min(0.0, max(distance, axis["min_position_limit"] - z))

    def jog_z(self, distance):
        self.command.mode(linuxcnc.MODE_MANUAL)
        self.command.wait_complete(1)
        self.stat.poll()
        joint_mode = self.stat.motion_mode == linuxcnc.TRAJ_MODE_FREE
        speed = Z_JOG_SPEED if distance > 0 else -Z_JOG_SPEED
        # joint 2 and axis Z are both number 2
        self.command.jog(linuxcnc.JOG_INCREMENT, joint_mode, 2, speed,
                         abs(distance))

    def start_z_up(self):
        self.command.mode(linuxcnc.MODE_MDI)
        self.command.wait_complete(1)
        self.command.mdi("G20 G94 G53 G1 Z%.4f F%d" % (Z_TOP, Z_UP_FEED))

    def z_move_done(self):
        self.stat.poll()
        return self.stat.interp_state == linuxcnc.INTERP_IDLE and self.stat.inpos

    def manual_mode(self):
        self.command.mode(linuxcnc.MODE_MANUAL)

    def stop(self):
        self.command.abort()


ERRORS = (OSError, ValueError, KeyError, subprocess.SubprocessError,
          linuxcnc.error)


class Window:
    def __init__(self, root):
        self.root = root
        self.machine = Machine()
        self.moving_z = False       # raising Z before bringing the carousel in
        self.cal = tk.BooleanVar(value=False)
        self.z_first = tk.BooleanVar(value=True)
        self.cal_buttons = []
        root.title("Carousel calibration")

        self.status = tk.Label(root, width=52, height=9, justify="left",
                               anchor="nw")
        self.status.grid(row=0, column=0, columnspan=2, padx=8, pady=8)

        turn = tk.LabelFrame(root, text="Turn carousel (pockets)")
        turn.grid(row=1, column=0, padx=8, sticky="n")
        for row, step in enumerate(STEPS):
            for col, sign, name in ((0, -1, "-"), (1, 1, "+")):
                tk.Button(turn, text="%s %g" % (name, step), width=10,
                          command=lambda d=sign * step: self.turn(d)
                          ).grid(row=row, column=col, padx=3, pady=2)

        zframe = tk.LabelFrame(root, text="Jog Z (inches)")
        zframe.grid(row=1, column=1, padx=8, sticky="n")
        for row, step in enumerate(Z_STEPS):
            for col, sign, name in ((0, -1, "down"), (1, 1, "up")):
                tk.Button(zframe, text="%s %g" % (name, step), width=10,
                          command=lambda d=sign * step: self.jog_z(d)
                          ).grid(row=row, column=col, padx=3, pady=2)

        self.zero_button = tk.Button(root, text="Zero here (pocket 1)",
                                     height=2)
        self.zero_button.config(
            command=lambda: set_zero(root, self.zero_button))
        self.zero_button.grid(row=2, column=0, sticky="ew", padx=8, pady=8)
        tk.Button(root, text="Record Z as tool change height", height=2,
                  command=self.record_height
                  ).grid(row=2, column=1, sticky="ew", padx=8, pady=8)

        cal = tk.LabelFrame(root, text="Move carousel")
        cal.grid(row=3, column=0, columnspan=2, sticky="ew", padx=8, pady=4)
        tk.Checkbutton(cal, text="Calibration mode (bypass carousel-out "
                       "interlock)", variable=self.cal
                       ).grid(row=0, column=0, columnspan=6, sticky="w")
        tk.Checkbutton(cal, text="Raise Z all the way before moving the "
                       "carousel in", variable=self.z_first
                       ).grid(row=1, column=0, columnspan=6, sticky="w")
        for col, (name, action) in enumerate((
                ("Down", self.down), ("Up", self.up),
                ("In", self.carousel_in), ("Out", self.carousel_out))):
            button = tk.Button(cal, text=name, width=10, height=2,
                               command=lambda a=action: self.guarded(a))
            button.grid(row=2, column=col, padx=4, pady=4)
            self.cal_buttons.append(button)
        release = tk.Button(cal, text="Release tool", width=10, height=2,
                            command=lambda: self.guarded(self.release))
        release.grid(row=2, column=4, padx=4, pady=4)
        self.cal_buttons.append(release)
        # clamping is allowed at any time
        tk.Button(cal, text="Clamp tool", width=10, height=2,
                  command=self.clamp).grid(row=2, column=5, padx=4, pady=4)

        tk.Button(root, text="STOP", height=2, bg="red", fg="white",
                  command=self.stop
                  ).grid(row=4, column=0, columnspan=2, sticky="ew", padx=8,
                         pady=8)

        self.heartbeat()
        self.refresh()

    # -- calibration override --------------------------------------------

    def heartbeat(self):
        """Keep the HAL override alive while the checkbox is ticked."""
        try:
            set_signal("atc-cal-request", self.cal.get())
            set_signal("atc-cal-heartbeat", True)
            set_signal("atc-cal-heartbeat", False)
        except (OSError, subprocess.SubprocessError):
            pass                    # the status text reports this
        self.root.after(300, self.heartbeat)

    # -- carousel cylinders ----------------------------------------------

    def ready(self):
        """True if a carousel cylinder may be switched now."""
        if self.moving_z:
            return False
        if not (self.cal.get() and signal("atc-cal-active")
                and read_pins().get("idle") == "TRUE"):
            messagebox.showwarning(
                "Not moved", "Needs calibration mode, machine on, no program "
                "running, spindle off, and nothing moving.")
            return False
        return True

    def guarded(self, action):
        try:
            if self.ready():
                action()
        except ERRORS as e:
            messagebox.showerror("Not moved", str(e))

    def down(self):
        set_signal("atc-cal-down", True)

    def up(self):
        if not signal("atc-out-limit-switch") or signal("atc-in-request"):
            messagebox.showwarning("Not moved",
                                   "Move the carousel out before raising it.")
            return
        set_signal("atc-cal-down", False)

    def carousel_in(self):
        if not signal("atc-down-limit-switch"):
            messagebox.showwarning("Not moved",
                                   "Move the carousel down first.")
            return
        if not self.z_first.get() or self.machine.z() >= Z_TOP - Z_AT_TOP:
            self.energize_in()
            return
        reason = self.machine.why_z_cannot_move()
        if reason:
            messagebox.showwarning("Not moved", reason)
            return
        self.machine.start_z_up()
        self.moving_z = True
        self.root.after(250, self.finish_z_up, 0)

    def energize_in(self):
        # hold the carousel down too, so the front panel button cannot raise it
        if not signal("atc-down-limit-switch"):
            messagebox.showwarning("Not moved",
                                   "The carousel is no longer down.")
            return
        set_signal("atc-cal-down", True)
        set_signal("atc-in-request", True)

    def finish_z_up(self, polls):
        if not self.moving_z:
            return                  # STOP was pressed
        try:
            at_top = self.machine.z() >= Z_TOP - Z_AT_TOP
            # give the MDI command time to start before believing "done"
            done = self.machine.z_move_done() and (at_top or polls >= 4)
            if not done and polls < 120:
                self.root.after(250, self.finish_z_up, polls + 1)
                return
            self.moving_z = False
            if polls >= 120:
                self.machine.stop()
            self.machine.manual_mode()
            if self.machine.z() < Z_TOP - Z_AT_TOP:
                messagebox.showwarning(
                    "Not moved", "Z did not reach the top, so the carousel "
                    "was left out.")
                return
            # the interlock needs a moment to see that Z has stopped
            self.root.after(250, self.guarded, self.energize_in)
        except ERRORS as e:
            self.moving_z = False
            messagebox.showerror("Not moved", str(e))

    def carousel_out(self):
        if self.machine.z() < Z_TOP - Z_AT_TOP and not messagebox.askyesno(
                "Carousel out", "Z is not at the top. Is the tool clear of "
                "the pocket?"):
            return
        set_signal("atc-in-request", False)

    # -- drawbar -----------------------------------------------------------

    def release(self):
        if not messagebox.askyesno(
                "Release tool", "The holder will drop if nothing is holding "
                "it. Is it in a pocket, or are you holding it?"):
            return
        # the dialog may have been open a while
        if signal("atc-cal-active"):
            set_signal("atc-cal-release", True)

    def clamp(self):
        try:
            set_signal("atc-cal-release", False)
        except ERRORS as e:
            messagebox.showerror("Not clamped", str(e))

    # -- turning, Z and recording ----------------------------------------

    def turn(self, distance):
        try:
            if (abs(distance) >= 0.1 and not signal("atc-out-limit-switch")
                    and not messagebox.askyesno(
                        "Turn carousel", "The carousel is not out. Is the "
                        "tool clear of it?")):
                return
        except ERRORS as e:
            messagebox.showerror("Jog failed", str(e))
            return
        jog(distance)

    def jog_z(self, distance):
        try:
            if self.moving_z:
                return
            reason = self.machine.why_z_cannot_move()
            if reason:
                messagebox.showwarning("Not moved", reason)
                return
            if not signal("z-is-still"):
                return              # limits are worked out from a stopped Z
            distance = self.machine.limited(distance)
            if abs(distance) < 0.00005:
                messagebox.showinfo("Not moved", "Z is at its limit.")
                return
            self.machine.jog_z(distance)
        except ERRORS as e:
            messagebox.showerror("Jog failed", str(e))

    def record_height(self):
        try:
            z = self.machine.z()
            if not messagebox.askyesno(
                    "Tool change height",
                    "Save Z %.4f (machine coordinates) as the tool change "
                    "height?" % z):
                return
            write_value(INI, "TOOL_CHANGE_Z", z)
        except ERRORS as e:
            messagebox.showerror("Not saved", str(e))

    def stop(self):
        self.moving_z = False
        try:
            self.machine.stop()
        except ERRORS as e:
            messagebox.showerror("Stop failed", str(e))

    # -- status ------------------------------------------------------------

    def status_text(self):
        pins = read_pins()
        if not pins:
            return "atc-index not found. Is LinuxCNC running?"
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

        def where(a, b, a_name, b_name):
            found = [name for name, sig in ((a_name, a), (b_name, b))
                     if signal(sig)]
            return found[0] if len(found) == 1 else "between / unknown"

        return "\n".join((
            "position %s pockets, nearest pocket %s"
            % (pins.get("pos-fb", "?"), pins.get("current-pocket", "?")),
            state,
            "carousel height: " + where(
                "atc-up-limit-switch", "atc-down-limit-switch", "up", "down"),
            "carousel: " + where(
                "atc-in-limit-switch", "atc-out-limit-switch", "in", "out"),
            "drawbar release: %s, sensors: %s" % (
                "ON" if signal("atc-release-solenoid") else "off",
                where("drawbar-clamped", "drawbar-released",
                      "clamped", "released")),
            "Z %.4f (machine)" % self.machine.z(),
            "saved tool change height %.4f"
            % configured_value(INI, "TOOL_CHANGE_Z"),
            "CALIBRATION MODE" if signal("atc-cal-active") else "",
        ))

    def refresh(self):
        try:
            self.status.config(text=self.status_text())
            state = "normal" if self.cal.get() else "disabled"
            for button in self.cal_buttons:
                button.config(state=state)
        except ERRORS:
            self.status.config(text="cannot read LinuxCNC. Is it running, and\n"
                                    "rip-environment loaded in this shell?")
        self.root.after(300, self.refresh)


def main():
    root = tk.Tk()
    try:
        Window(root)
    except linuxcnc.error as e:
        root.withdraw()
        messagebox.showerror("Cannot start", "%s\nIs LinuxCNC running?" % e)
        return
    root.mainloop()


if __name__ == "__main__":
    main()
