"""Run the hidden acceptance tests on the checkout in the current directory: one `HIDDEN <test> PASS|FAIL` line each.

Usage (from the checkout): python <this dir>/run.py
"""

from pathlib import Path
import sys
import unittest

sys.dont_write_bytecode = True
sys.path[:0] = [str(Path.cwd()), str(Path(__file__).resolve().parent)]

import test_hidden  # noqa: E402  (the checkout must be on sys.path first)


def main() -> None:
    loader = unittest.TestLoader()
    for name in loader.getTestCaseNames(test_hidden.HiddenTest):
        result = unittest.TestResult()
        test_hidden.HiddenTest(name).run(result)
        problems = result.failures + result.errors
        detail = f"  {problems[0][1].strip().splitlines()[-1]}" if problems else ""
        print(f"HIDDEN {name.removeprefix('test_').replace('_', '-')} {'FAIL' if problems else 'PASS'}{detail}")


if __name__ == "__main__":
    main()
