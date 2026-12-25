"""Run one test file with every subprocess timeout multiplied: sanitized programs and their compiles are several times slower."""
import os
import subprocess
import sys
import unittest

SCALE = float(os.environ.get('ANYPS3_SANITIZE_TIMEOUT_SCALE', '10'))
original = subprocess.run


def run(*args, timeout=None, **kwargs):
    return original(*args, timeout=None if timeout is None else timeout * SCALE, **kwargs)


subprocess.run = run
sys.path.insert(0, os.getcwd())
directory, pattern = os.path.split(sys.argv[1])
unittest.main(module=None, argv=['sanitize', 'discover', '-s', directory, '-p', pattern, '-t', '.', '-v', *sys.argv[2:]])
