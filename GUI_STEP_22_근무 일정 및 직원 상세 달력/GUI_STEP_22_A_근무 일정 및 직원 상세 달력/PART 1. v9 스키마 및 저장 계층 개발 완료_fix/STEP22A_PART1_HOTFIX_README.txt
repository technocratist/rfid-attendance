STEP 22-A PART 1 — Administrator account concurrency test isolation hotfix

Apply only tests/test_admin_account_management.py to the project root.
First check git diff for any local changes to that file and preserve them.

Changes:
- Import gc.
- Collect unreachable cyclic objects on the test/main thread immediately
  before the ThreadPoolExecutor in both cross-disable and self-disable tests.
- Preserve both workers, Barrier(2), 5-second barrier timeout,
  10-second Future timeout, expected results [False, True], and DB assertions.
- No changes to application code, authentication, SQLite, or migrations.
- No database migration or data reset required.

Validation in Linux (Python 3.12.16, PART 1 v9 source overlay):
- Account management suite: 35 tests, 32 passed, 3 skipped (no desktop).
- Controlled Tcl cyclic-object probe: both concurrent tests passed,
  0 Tcl destructor errors with the patch.
- The exact Windows GUI suite failure has not been reproduced here;
  Windows integration acceptance remains required.

Windows PowerShell (in the project root):
python -m unittest discover -s tests -p "test_admin_account_management.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v

Run the GUI and full regression suites sequentially without interacting
with the test windows. Do not apply any timeout increases to hide failures.
