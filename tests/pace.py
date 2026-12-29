"""How patient the tests are. Some computers in the test farm are twenty times slower than a present-day one."""

import os

SLOW = float(os.environ.get("MANYHANDS_TEST_SLOW") or 1)
