"""Keeps two computers from writing to one workspace at the same time.

A MarkZeroPDF folder is often kept in OneDrive or another synced location. The service on one computer handles
many people and agents safely, but two computers each running their own service on a synced copy of the same
records would overwrite each other. While a workspace is open, a small marker file in its data folder names the
computer using it. A second computer that sees a fresh marker stops with an explanation instead of starting.
"""
import atexit
import getpass
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import time

from store import Problem

MARKER = "in-use.json"
BEAT = 60            # seconds between updates while the service runs
FRESH = 180          # a marker older than this belongs to a service that has stopped


def _write(path, record):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8", suffix=".tmp") as handle:
        json.dump(record, handle)
        partial = handle.name
    os.replace(partial, path)


def holder(data):
    """The marker left by whoever has this workspace open, or None."""
    try:
        record = json.loads((Path(data) / MARKER).read_text(encoding="utf-8"))
        return record if isinstance(record, dict) and isinstance(record.get("seen"), (int, float)) else None
    except (OSError, ValueError):
        return None


def claim(data, *, computer=None, clock=time.time):
    """Mark this workspace as open on this computer. Raises Problem when another computer is using it now.

    Returns a function that removes the marker. It also runs by itself when the service exits.
    """
    data = Path(data)
    computer = computer or socket.gethostname()
    path = data / MARKER
    other = holder(data)
    if other and other.get("computer") != computer:
        idle = clock() - other["seen"]
        if idle < FRESH:
            who = str(other.get("computer") or "another computer")[:80]
            person = str(other.get("user") or "")[:80]
            raise Problem(f"This workspace is open on {who}" + (f" ({person})" if person else "") + ". "
                          "Two computers writing to the same synced folder at once would damage the review records. "
                          f"Close MarkZeroPDF on {who}, wait about three minutes for the folder to finish syncing, then start it here. "
                          "To work together, everyone uses the one running copy instead. See \"Share with a teammate\" in the guide.")
    record = dict(computer=computer, user=getpass.getuser(), process=os.getpid(), started=clock(), seen=clock())
    _write(path, record)
    stop = threading.Event()

    def beat():
        while not stop.wait(BEAT):
            record["seen"] = clock()
            try:
                _write(path, record)
            except OSError:
                pass             # a sync client can hold the file for a moment; the next beat tries again

    def release():
        if stop.is_set():
            return
        stop.set()
        mine = holder(data)
        if mine and mine.get("computer") == computer and mine.get("process") == record["process"]:
            try:
                path.unlink()
            except OSError:
                pass

    threading.Thread(target=beat, name="markzeropdf-workspace-marker", daemon=True).start()
    atexit.register(release)
    return release
