#!/usr/bin/env python3
"""Read the settings out of the Yaskawa G5 spindle inverter. Read-only.

Connect a USB to RS-232 adapter to connector 6CN, then:
    python3 read_g5.py                 (uses /dev/ttyUSB0)
    python3 read_g5.py /dev/serial/by-id/...

It finds the baud rate, parity and address, reads every register from 0x000 to
0x4FF and writes the results to g5-registers-<date>.txt. The only Modbus
function it can send is 03h (read registers), so it cannot change a setting.

Register addresses are from Yaskawa manual TM4025. The values are saved raw:
the EMS high-speed firmware may scale frequencies differently from standard.
"""

import os
import select
import struct
import sys
import time

LAST_REGISTER = 0x4FF
BAUDS = (9600, 4800, 2400, 1200)
PARITIES = ("N", "E", "O")
ADDRESSES = (0x1F,) + tuple(range(1, 0x1F))   # factory default first
TIMEOUT = 0.4

# first register of a run: parameter names for that run
PARAMS = {
    0x020: ("U1-01 U1-02 U1-03 U1-04 U1-05 U1-06 U1-07 U1-08 U1-09 U1-10 "
            "U1-11 U1-12 U1-13 U1-14 U1-15 U1-16 U1-17 U1-18 U1-19 U1-20 "
            "U1-21 U1-22 U1-23 U1-24 U1-25 U1-26 U1-27 U1-28 "),
    0x03D: ("U1-32 U1-33 U1-34 "),
    0x080: ("U2-01 U2-02 U2-03 U2-04 U2-05 U2-06 U2-07 U2-08 U2-09 U2-10 "
            "U2-11 U2-12 U2-13 U2-14 "),
    0x090: ("U3-01 U3-02 U3-03 U3-04 U3-05 U3-06 U3-07 U3-08 "),
    0x100: ("A1-00 A1-01 A1-02 A1-03 A1-04 "),
    0x180: ("b1-01 b1-02 b1-03 b1-04 b1-05 b1-06 b1-07 b2-01 b2-02 b2-03 "
            "b2-04 "),
    0x18E: ("b3-01 b3-02 b3-03 "),
    0x192: ("b4-01 b4-02 b5-01 b5-02 b5-03 b5-04 b5-05 b5-06 b5-07 b5-08 "
            "b6-01 b6-02 b6-03 b6-04 b7-01 b7-02 b8-01 b8-02 b9-01 b9-02 "),
    0x200: ("C1-01 C1-02 C1-03 C1-04 C1-05 C1-06 C1-07 C1-08 C1-09 C1-10 "
            "C1-11 C2-01 C2-02 C2-03 C2-04 C3-01 C3-02 C3-03 C3-04 C4-01 "
            "C4-02 C5-01 C5-02 C5-03 C5-04 C5-05 C5-06 C5-07 C6-01 C6-02 "
            "C6-03 C7-01 C7-02 "),
    0x22A: ("C8-08 "),
    0x240: ("C8-30 "),
    0x280: ("d1-01 d1-02 d1-03 d1-04 d1-05 d1-06 d1-07 d1-08 d1-09 d2-01 "
            "d2-02 d3-01 d3-02 d3-03 d3-04 d4-01 d4-02 d5-01 d5-02 d5-03 "
            "d5-04 d5-05 d5-06 "),
    0x300: ("E1-01 E1-02 E1-03 E1-04 E1-05 E1-06 E1-07 E1-08 E1-09 E1-10 "
            "E1-11 E1-12 E1-13 "),
    0x30E: ("E2-01 E2-02 E2-03 E2-04 E2-05 E2-06 E2-07 E2-08 E2-09 E3-01 "
            "E4-01 E4-02 E4-03 E4-04 E4-05 E4-06 E4-07 E5-01 E5-02 E5-03 "
            "E5-04 E5-05 E5-06 "),
    0x380: ("F1-01 F1-02 F1-03 F1-04 F1-05 F1-06 F1-07 F1-08 F1-09 F1-10 "
            "F1-11 F1-12 F1-13 F2-01 F3-01 F4-01 F4-02 F4-03 F4-04 F5-01 "
            "F5-02 F6-01 F7-01 F1-14 "),
    0x400: ("H1-01 H1-02 H1-03 H1-04 H1-05 H1-06 H2-01 H2-02 H2-03 H3-01 "
            "H3-02 H3-03 H3-04 H3-05 H3-06 H3-07 H3-08 H3-09 H3-10 H3-11 "
            "H3-12 H4-01 H4-02 H4-03 H4-04 H4-05 H4-06 H4-07 H5-01 H5-02 "
            "H5-03 H5-04 H5-05 "),
    0x480: ("L1-01 L1-02 L2-01 L2-02 L2-03 L2-04 L2-05 L2-06 L3-01 L3-02 "
            "L3-03 L3-04 L3-05 L3-06 "),
    0x490: ("L4-01 L4-02 L4-03 L4-04 L4-05 L5-01 L5-02 L5-03 L6-01 L6-02 "
            "L6-03 L6-04 L6-05 L6-06 L7-01 L7-02 L7-03 L7-04 "),
    0x4A4: ("L8-01 L8-02 L8-03 "),
    0x4A8: ("L8-05 "),
    0x4AA: ("L8-07 "),
}
NAMES = {start + i: name
         for start, names in PARAMS.items()
         for i, name in enumerate(names.split())}

# the settings needed to choose and set up a replacement drive
KEY = (
    ("b1-01", "speed reference source (1 = terminals)"),
    ("b1-02", "run command source (1 = terminals)"),
    ("C1-01", "acceleration time"),
    ("C1-02", "deceleration time"),
    ("C6-01", "carrier frequency upper limit"),
    ("E1-01", "input voltage"),
    ("E1-03", "V/f pattern (15 = custom)"),
    ("E1-04", "maximum frequency"),
    ("E1-05", "maximum voltage"),
    ("E1-06", "frequency at maximum voltage"),
    ("E1-07", "middle frequency"),
    ("E1-08", "middle voltage"),
    ("E1-09", "minimum frequency"),
    ("E1-10", "minimum voltage"),
    ("E2-01", "motor rated current"),
    ("E2-04", "motor poles"),
    ("L1-01", "motor overload protection"),
)


def crc16(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return struct.pack("<H", crc)


def read_request(address, register):
    """Function 03h, one register. Nothing here can write."""
    body = struct.pack(">BBHH", address, 0x03, register, 1)
    return body + crc16(body)


def parse_reply(address, reply):
    """('ok', value), ('refused', code) or None if there is no valid reply."""
    for length in (7, 5):
        frame = reply[:length]
        if len(frame) < length or frame[0] != address:
            continue
        if crc16(frame[:-2]) != frame[-2:]:
            continue
        if length == 7 and frame[1] == 0x03 and frame[2] == 2:
            return "ok", struct.unpack(">H", frame[3:5])[0]
        if length == 5 and frame[1] & 0x80:
            return "refused", frame[2]
    return None


class Port:
    def __init__(self, path):
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)

    def configure(self, baud, parity):
        import termios
        speed = getattr(termios, "B%d" % baud)
        cflag = termios.CS8 | termios.CREAD | termios.CLOCAL
        if parity != "N":
            cflag |= termios.PARENB
        if parity == "O":
            cflag |= termios.PARODD
        cc = termios.tcgetattr(self.fd)[6]
        cc[termios.VMIN] = 0
        cc[termios.VTIME] = 0
        termios.tcsetattr(self.fd, termios.TCSANOW,
                          [0, 0, cflag, 0, speed, speed, cc])

    def transact(self, address, register):
        import termios
        time.sleep(0.01)                      # gap between messages
        termios.tcflush(self.fd, termios.TCIOFLUSH)
        os.write(self.fd, read_request(address, register))
        reply = b""
        end = time.monotonic() + TIMEOUT
        while True:
            result = parse_reply(address, reply)
            left = end - time.monotonic()
            if result or left <= 0:
                return result
            if select.select([self.fd], [], [], left)[0]:
                reply += os.read(self.fd, 64)


def find_drive(port):
    for baud in BAUDS:
        for parity in PARITIES:
            port.configure(baud, parity)
            print("trying %d baud, 8%s1, all addresses..." % (baud, parity))
            for address in ADDRESSES:
                if port.transact(address, 0x180):
                    return baud, parity, address
    return None


def read_all(port, address):
    values, failed = {}, []
    for register in range(LAST_REGISTER + 1):
        if register % 0x100 == 0:
            print("reading 0x%03X..." % register)
        for _ in range(3):
            result = port.transact(address, register)
            if result:
                break
        if not result:
            failed.append(register)
            if len(failed) > 20:
                print("Too many registers with no reply, stopping early.")
                break
        elif result[0] == "ok":
            values[register] = result[1]
    return values, failed


def report(settings, values, failed):
    by_name = {NAMES[r]: v for r, v in values.items() if r in NAMES}
    lines = ["Yaskawa G5 register dump, %s" % time.strftime("%Y-%m-%d %H:%M"),
             "%d baud, 8%s1, address %d" % settings,
             "Values are raw register contents, not scaled.",
             "", "KEY SETTINGS"]
    for name, meaning in KEY:
        lines.append("  %-6s %6s  %s" % (name, by_name.get(name, "-"), meaning))
    lines += ["", "ALL REGISTERS THAT ANSWERED",
              "  register  name    decimal  hex"]
    for register in sorted(values):
        v = values[register]
        lines.append("  0x%03X     %-6s  %7d  %04X"
                     % (register, NAMES.get(register, ""), v, v))
    if failed:
        lines += ["", "NO REPLY: " + " ".join("0x%03X" % r for r in failed)]
    return "\n".join(lines) + "\n"


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "/dev/ttyUSB0"
    try:
        port = Port(path)
    except OSError as e:
        print("Cannot open %s: %s" % (path, e.strerror))
        return 1
    settings = find_drive(port)
    if not settings:
        print("No reply. Check that the drive is powered, that transmit and\n"
              "receive are not swapped (6CN pins 1 and 2), and the ground.")
        return 1
    print("Drive found: %d baud, 8%s1, address %d" % settings)
    values, failed = read_all(port, settings[2])
    text = report(settings, values, failed)
    name = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        time.strftime("g5-registers-%Y%m%d-%H%M%S.txt"))
    with open(name, "w") as f:
        f.write(text)
    print(text.split("ALL REGISTERS")[0])
    print("%d registers saved to %s" % (len(values), name))
    return 0


if __name__ == "__main__":
    sys.exit(main())
