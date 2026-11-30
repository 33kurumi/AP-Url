"""Standalone entry point; source users continue to use run.py."""
import os
import sys

# Windowed Python has no console handles; third-party imports may still print.
for stream in ('stdout', 'stderr'):
    if getattr(sys, stream) is None:
        setattr(sys, stream, open(os.devnull, 'w', encoding='utf-8'))

from apurl.packaged_startup import main

if __name__ == '__main__':
    raise SystemExit(main())
