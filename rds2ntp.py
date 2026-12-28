#!/usr/bin/env python3
"""Feed RDS clock time (group 4A, sent once a minute) to chrony/ntpd via SHM.

Reads redsea's newline-delimited JSON on stdin:
    rtl_fm ... | redsea -r 171k | rds2ntp.py
"""
import argparse
import json
import os
import sys
import threading
import time
from datetime import datetime

NS = 1_000_000_000
MIN_EPOCH = 1_735_689_600  # 2025-01-01; anything earlier is a decode error


class Checker:
    """Accept a sample only if it agrees with the previous one.

    Compares against the monotonic clock, not the system clock, so a wrong
    system clock (or chrony stepping it) doesn't cause rejections.
    """

    def __init__(self, tolerance):
        self.tolerance = tolerance
        self.previous = None

    def accept(self, rds, mono):
        base = rds - mono
        previous, self.previous = self.previous, base
        if rds < MIN_EPOCH:
            self.previous = previous
            return False, "implausible date"
        if previous is None:
            return False, "first sample, waiting for a second to confirm it"
        if abs(base - previous) > self.tolerance:
            return False, f"disagrees with previous sample by {base - previous:+.3f}s"
        return True, "ok"


class Watchdog:
    """Exit if no RDS data arrives for `timeout` seconds.

    rtl_fm can freeze without exiting, e.g. after the computer has slept.
    The monotonic clock stands still during sleep, so sleeping itself
    doesn't count towards the timeout.
    """

    EXIT_CODE = 3

    def __init__(self, timeout):
        self.timeout = timeout
        self.last = time.monotonic()
        threading.Thread(target=self._run, daemon=True).start()

    def feed(self):
        self.last = time.monotonic()

    def _run(self):
        while time.monotonic() - self.last < self.timeout:
            time.sleep(1)
        print(f"No RDS data for {self.timeout}s: radio frozen or no signal, exiting",
              file=sys.stderr, flush=True)
        os._exit(self.EXIT_CODE)  # the main thread is blocked reading stdin


class Debug:
    """Print a status line to stderr at a fixed interval, even with no signal."""

    def __init__(self, interval, shm):
        self.interval, self.shm = interval, shm
        self.lock = threading.Lock()
        self.groups = self.ct = self.sent = self.skipped = 0
        self.window = 0
        self.bler = self.pi = self.ps = self.last_ct = None
        self.pending = False  # a sample was written and not yet seen as read
        threading.Thread(target=self._run, daemon=True).start()

    @staticmethod
    def log(msg):
        print(f"[debug {datetime.now():%H:%M:%S}] {msg}", file=sys.stderr, flush=True)

    def group(self, data):
        with self.lock:
            self.groups += 1
            self.window += 1
            self.bler = data.get("bler", self.bler)
            self.pi = data.get("pi", self.pi)
            self.ps = data.get("ps", self.ps)
        if data.get("group") == "4A":
            self.log(f"4A group: clock_time={data.get('clock_time')} "
                     f"bler={data.get('bler')}% raw={data.get('raw_data')}")

    def sample(self, ok):
        with self.lock:
            self.ct += 1
            self.last_ct = time.monotonic()
            if ok:
                self.sent += 1
                self.pending = self.shm is not None
            else:
                self.skipped += 1

    def _run(self):
        last = time.monotonic()
        ticks = 0
        while True:
            time.sleep(1)
            ticks += 1
            with self.lock:
                # The daemon clears 'valid' once it has read the sample
                read = self.pending and not self.shm.ref.valid
                if read:
                    self.pending = False
            if read:
                self.log("sample was read by the NTP daemon")
            if ticks % self.interval:
                continue
            now = time.monotonic()
            with self.lock:
                rate, self.window = self.window / (now - last), 0
                age = "never" if self.last_ct is None else f"{now - self.last_ct:.0f}s ago"
                line = (f"{rate:.1f} groups/s (max 11.4) bler={self.bler}% pi={self.pi} "
                        f"ps={self.ps!r} | clock times: {self.ct}, last {age}, "
                        f"accepted {self.sent}, skipped {self.skipped}"
                        f"{' | sample not read yet' if self.pending else ''}")
            last = now
            self.log(line)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--unit", type=int, default=2, help="SHM unit (default 2)")
    ap.add_argument("--delay", type=float, default=0.0,
                    help="seconds between the true time and reception here (default 0)")
    ap.add_argument("--tolerance", type=float, default=1.0,
                    help="max disagreement between consecutive samples (default 1.0)")
    ap.add_argument("--dry-run", action="store_true", help="print only, don't write SHM")
    ap.add_argument("--debug", nargs="?", type=int, const=10, metavar="SECONDS",
                    help="print a status line every SECONDS (default 10) to stderr")
    ap.add_argument("--stall-timeout", type=int, default=30, metavar="SECONDS",
                    help="exit if no RDS data arrives for this long (default 30, 0 = never)")
    args = ap.parse_args()
    if args.debug is not None and args.debug < 1:
        ap.error("--debug interval must be at least 1")

    shm = None
    if not args.dry_run:
        from ntp_shm import NtpShm
        shm = NtpShm(args.unit)

    checker = Checker(args.tolerance)
    debug = Debug(args.debug, shm) if args.debug else None
    watchdog = Watchdog(args.stall_timeout) if args.stall_timeout > 0 else None
    for line in iter(sys.stdin.buffer.readline, b""):
        # Timestamp first, before any parsing
        received_ns, mono = time.time_ns(), time.monotonic()
        if watchdog:
            watchdog.feed()
        try:
            data = json.loads(line)
            clock = data.get("clock_time")
            if debug:
                debug.group(data)
            if clock is None:
                continue
            rds = datetime.fromisoformat(clock.replace("Z", "+00:00")).timestamp()
        except (ValueError, AttributeError):
            continue

        received_ns -= int(args.delay * NS)
        ok, reason = checker.accept(rds, mono)
        if ok and shm:
            shm.update(int(rds) * NS, received_ns, precision=-3)
        if debug:
            debug.sample(ok)
        status = ("dry-run" if args.dry_run else "sent") if ok else "skipped"
        print(f"{clock}  system-rds={received_ns / NS - rds:+.3f}s  {status}: {reason}",
              flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
