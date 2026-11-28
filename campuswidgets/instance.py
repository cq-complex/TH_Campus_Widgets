"""Graceful instance handover through two small files in the locked local profile."""

import logging
from os import getpid
from secrets import token_hex
from time import monotonic, sleep

from PySide6.QtCore import QTimer


OWNER_FILE = "instance-owner"
EXIT_FILE = "instance-exit"


def read_signal(path):
    try:
        with path.open("rb") as file:
            return file.read(80)
    except OSError:
        return b""


class InstanceListener(QTimer):
    def __init__(self, folder, shutdown, parent=None):
        super().__init__(parent, interval=200)
        self.owner_file = folder / OWNER_FILE
        self.exit_file = folder / EXIT_FILE
        self.token = f"{getpid()} {token_hex(24)}".encode("ascii")
        self.timeout.connect(self.check_request)
        try:
            self.owner_file.write_bytes(self.token)
        except OSError:
            logging.exception("Could not initialize instance handover")
        else:
            self.start()
        self.shutdown = shutdown

    def check_request(self):
        if self.isActive() and read_signal(self.exit_file) == self.token:
            self.close()
            self.shutdown()

    def close(self):
        self.stop()
        for path in (self.owner_file, self.exit_file):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logging.exception("Could not clean up instance handover file %s", path.name)


def take_over(lock, folder, owner_pid):
    # The incumbent may still be starting. Always wait for its lock to be released.
    deadline = monotonic() + 2
    while monotonic() < deadline:
        if lock.tryLock(0):
            return True
        if send_exit_request(folder, owner_pid):
            return lock.tryLock(10000)
        sleep(0.1)
    return False


def send_exit_request(folder, pid):
    token = read_signal(folder / OWNER_FILE)
    if not token.startswith(f"{pid} ".encode("ascii")) or len(token.partition(b" ")[2]) != 48:
        return False
    try:
        (folder / EXIT_FILE).write_bytes(token)
    except OSError:
        return False
    return True
