"""Atomic replacement with bounded retries for transient Windows file locks."""
import os
import time


def atomic_replace(source, destination):
    for attempt in range(8):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(min(0.01 * (2 ** attempt), 0.2))
