"""Run the unchanged card regression suite and capture both competing workers.

No production files, DB policy, assertions or retry limits are modified.
Optional --collect-main-before-target is a diagnostic A/B intervention only.
"""
from __future__ import annotations

import argparse
from collections import deque
import faulthandler
import gc
from pathlib import Path
import platform
import sqlite3
import sys
import threading
import time
import unittest


TARGET_MODULE = "test_admin_card_state_integrity"
TARGET_METHOD = "test_concurrent_duplicate_registration_and_assignment"
TARGET_ID = f"{TARGET_MODULE}.StateTests.{TARGET_METHOD}"
MAIN_THREAD = threading.main_thread().ident


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target-only", action="store_true",
                        help="Run only the original failing test, without preceding GUI tests.")
    parser.add_argument("--collect-main-before-target", action="store_true",
                        help="A/B trial: collect prior unreachable objects on the main test thread.")
    parser.add_argument("--output", type=Path, help="Diagnostic log file to write.")
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    if not (root / "tests").is_dir():
        parser.error("Run this from the RFID project, with its tests directory.")
    if threading.get_ident() != MAIN_THREAD:
        parser.error("Diagnostic suite must run on the main thread.")
    default_name = "rfid_card_contention"
    if args.target_only:
        default_name += "_isolated"
    if args.collect_main_before_target:
        default_name += "_main_gc"
    path = args.output or root / (default_name + ".log")
    start = time.monotonic()
    current = None
    preceding = deque(maxlen=12)
    target_runs = 0
    gc_started = {}
    worker_gc = {}
    original_executor = None
    module = None
    original_unraisablehook = sys.unraisablehook

    with path.open("wb", buffering=0) as log:
        def emit(message):
            # Unbuffered short lines; do not acquire an application lock while
            # observing a transaction or GC callback. No SQL, UID or locals.
            try:
                line = f"+{time.monotonic()-start:9.3f}s thread=0x{threading.get_ident():x} {message}\n"
                log.write(line.encode("utf-8", errors="replace"))
            except OSError:
                pass  # diagnostics must not change the original test outcome

        def gc_event(phase, info):
            if current != TARGET_ID:
                return
            tid = threading.get_ident()
            if phase == "start":
                gc_started[tid] = time.monotonic()
                if tid != MAIN_THREAD:
                    emit(f"GC_START generation={info.get('generation')}")
            elif phase == "stop":
                began = gc_started.pop(tid, None)
                if began is not None:
                    elapsed = time.monotonic() - began
                    if tid != MAIN_THREAD:
                        worker_gc[tid] = worker_gc.get(tid, 0.0) + elapsed
                    if tid != MAIN_THREAD or elapsed >= 0.25:
                        emit(f"GC_END generation={info.get('generation')} "
                             f"elapsed_ms={int(elapsed*1000)} collected={info.get('collected')} "
                             f"uncollectable={info.get('uncollectable')}")

        def observed_unraisable(args):
            if current == TARGET_ID:
                obj = args.object
                fn = getattr(obj, "__qualname__", type(obj).__name__)
                emit(f"UNRAISABLE type={args.exc_type.__name__} source={fn}")
            # Preserve the existing hook and all original stderr warnings.
            original_unraisablehook(args)

        class Result(unittest.TextTestResult):
            def startTest(self, test):
                nonlocal current, target_runs
                current = test.id()
                if current == TARGET_ID:
                    target_runs += 1
                    emit(f"TARGET_START preceding={list(preceding)!r}")
                    if args.collect_main_before_target:
                        emit("MAIN_GC_INTERVENTION_START")
                        began = time.monotonic()
                        collected = gc.collect()
                        emit(f"MAIN_GC_INTERVENTION_END collected={collected} "
                             f"elapsed_ms={int((time.monotonic()-began)*1000)}")
                    # Native watchdog has no Python polling thread triggering
                    # its own cyclic GC. It prints every thread's stack, no locals.
                    faulthandler.dump_traceback_later(2.0, repeat=True, file=log)
                super().startTest(test)

            def stopTest(self, test):
                nonlocal current
                if current == TARGET_ID:
                    faulthandler.cancel_dump_traceback_later()
                    emit("TARGET_END")
                    for tid, duration in worker_gc.items():
                        emit(f"GC_TOTAL worker=0x{tid:x} elapsed_ms={int(duration*1000)}")
                preceding.append(test.id())
                current = None
                super().stopTest(test)

        emit(f"Python={sys.version.split()[0]} SQLite={sqlite3.sqlite_version} "
             f"OS={platform.system()} {platform.release()}")
        emit(f"target_only={args.target_only} main_gc={args.collect_main_before_target} "
             f"gc_enabled={gc.isenabled()} gc_threshold={gc.get_threshold()}")
        try:
            loader = unittest.TestLoader()
            if args.target_only:
                loader.testNamePatterns = [f"*{TARGET_METHOD}"]
            suite = loader.discover(str(root / "tests"),
                                    pattern=(TARGET_MODULE + ".py" if args.target_only
                                             else "test_admin_*card*.py"))
            module = sys.modules.get(TARGET_MODULE)
            if module is not None:
                original_executor = module.ThreadPoolExecutor

                class ObservedExecutor(original_executor):
                    def map(self, fn, *iterables, **kwargs):
                        if current != TARGET_ID:
                            return super().map(fn, *iterables, **kwargs)

                        def observed(*fn_args):
                            phase = getattr(fn, "__name__", "worker")
                            began = time.monotonic()
                            emit(f"WORKER_START phase={phase}")
                            try:
                                value = fn(*fn_args)
                            except BaseException as exc:
                                elapsed = int((time.monotonic()-began)*1000)
                                emit(f"WORKER_ERROR phase={phase} type={type(exc).__name__} "
                                     f"elapsed_ms={elapsed}")
                                for note in getattr(exc, "__notes__", ()):
                                    if isinstance(note, str) and note.startswith("auth_db_stage="):
                                        emit(f"AUTH_NOTE {note.replace(chr(10), ' ')}")
                                tb = exc.__traceback__
                                while tb is not None:
                                    code = tb.tb_frame.f_code
                                    emit(f"WORKER_FRAME {Path(code.co_filename).name}:"
                                         f"{tb.tb_lineno} {code.co_name}")
                                    tb = tb.tb_next
                                raise
                            else:
                                emit(f"WORKER_RETURN phase={phase} "
                                     f"result={'expected_rejection' if value is None else type(value).__name__} "
                                     f"elapsed_ms={int((time.monotonic()-began)*1000)}")
                                return value
                        # Preserve map's normal ordering, exceptions, and
                        # shutdown; only observe each worker before re-raising.
                        return super().map(observed, *iterables, **kwargs)

                module.ThreadPoolExecutor = ObservedExecutor
            gc.callbacks.append(gc_event)
            sys.unraisablehook = observed_unraisable
            result = unittest.TextTestRunner(verbosity=2, resultclass=Result).run(suite)
            emit(f"SUMMARY ran={result.testsRun} errors={len(result.errors)} "
                 f"failures={len(result.failures)} skipped={len(result.skipped)} "
                 f"target_runs={target_runs}")
            if not target_runs:
                emit("TARGET_NOT_RUN: module import/discovery failed or test name changed")
            return 0 if result.wasSuccessful() and target_runs == 1 else 1
        finally:
            if current == TARGET_ID:
                faulthandler.cancel_dump_traceback_later()
            if gc_event in gc.callbacks:
                gc.callbacks.remove(gc_event)
            sys.unraisablehook = original_unraisablehook
            if module is not None and original_executor is not None:
                module.ThreadPoolExecutor = original_executor
            log.flush()
            print(f"Diagnostic log: {path}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
