"""Run the STEP 17 admin GUI suite (including the existing auth/navigation tests).

Usage: python -m scripts.run_admin_gui_tests [--require-gui]
Run from a desktop with --require-gui for release acceptance.
"""
import argparse
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]


def build_suite():
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    test_dir = str(ROOT / "tests")
    for pattern in ("test_admin_*.py", "test_gui_navigation.py",
                    "test_page_navigator.py", "test_auth_gui.py"):
        suite.addTests(loader.discover(test_dir, pattern=pattern, top_level_dir=test_dir))
    return suite


def main(argv=None):
    parser = argparse.ArgumentParser(description="STEP 17 administrator GUI integration suite")
    parser.add_argument("--require-gui", action="store_true",
                        help="Fail acceptance if any test is skipped (desktop verification)")
    args = parser.parse_args(argv)
    result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(build_suite())
    if not result.wasSuccessful():
        return 1
    if result.skipped:
        print(f"WARNING: {len(result.skipped)} skipped; desktop GUI verification is incomplete.")
        if args.require_gui:
            print("REJECTED: --require-gui requires zero skipped tests.")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
