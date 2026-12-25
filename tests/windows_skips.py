"""Tests that can't run on Windows, marked so a run there shows only real failures (the Windows test's report,
2026-12-24: 218 of 2,775 tests failed there, most of them the full edition's or Linux's own). On Linux they all run.

    @full_edition()               BMO's full edition: Windows has BMO Lite only (project mode, the big brains...)
    @linux_only("why")            Linux's own programs, paths, file modes or symlinks
"""
import os
import unittest

ON_WINDOWS = os.name == "nt"


def full_edition(why: str = ""):
    return unittest.skipIf(ON_WINDOWS, "the full edition's: Windows has BMO Lite only" + (f" ({why})" if why else ""))


def linux_only(why: str):
    return unittest.skipIf(ON_WINDOWS, f"Linux's own: {why}")


def every_test_in(namespace, mark) -> None:
    """A whole test file marked (called at its end, with full_edition(...) or linux_only(...))."""
    for value in list(namespace.values()):
        if isinstance(value, type) and issubclass(value, unittest.TestCase):
            mark(value)
