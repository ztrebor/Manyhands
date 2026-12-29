"""python -m tests: every test in one go. When they hang, it shows where and gives up."""

import faulthandler
import sys
import unittest

if __name__ == "__main__":
    faulthandler.dump_traceback_later(600, exit=True)
    unittest.main(module=None, argv=[sys.argv[0], "discover", "-s", "tests", "-v"])
