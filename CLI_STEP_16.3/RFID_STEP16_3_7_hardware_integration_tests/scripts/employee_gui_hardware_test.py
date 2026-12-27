"""STEP16.3.7: isolated hardware test fixtures and DB/log verification.

Run with python -m scripts.employee_gui_hardware_test. Never point this at a
production DB. The CLI only accesses a freshly prepared run under TEST_ROOT.
No production code or schema is modified; hold-lock acquires only a temporary
SQLite write reservation (no SQL writes, rollback in finally).
"""
import argparse
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3
import sys
import time
from uuid import uuid4

from app.database.connection import get_connection
from app.infrastructure.cli_deployment import CrashJournal, load_config
from app.infrastructure.rfid_reader import normalize_uid, validate_uid
from app.infrastructure.system_clock import local_datetime

ROOT = Path(__file__).resolve().parents[1]
TEST_ROOT = ROOT / "data" / "employee_gui_hardware_tests"
SCENARIOS = ("normal", "overnight", "fault", "missing", "locks")
DB_NAME = "attendance_hw.db"
NORMAL_EVENTS = [
    ("CHECK_IN", None), ("REVIEW", "ALREADY_CHECKED_IN"),
    ("CHECK_OUT", None), ("REVIEW", "NO_OPEN_SESSION"),
    ("UNREGISTERED", "CARD_NOT_FOUND"),
]
# Counts reflect the eight manual cases, including non-selected tags.
STEP_COUNTS = (1, 1, 2, 3, 3, 4, 4, 5)
STEP_SKIPS = (0, 1, 1, 1, 2, 2, 3, 3)
NORMAL_SKIPPED_SCANS = (2, 5, 7)
NORMAL_COMMITTED_SCANS = (1, 3, 4, 6, 8)
MARKER = "rfid-employee-hardware-test-v1"


def config_data(run_id, scenario):
    return {
        "db_path": DB_NAME,
        "branch_code": f"HW-{run_id}-{scenario}",
        "device_code": "HW-DEV",
        "mode": "HID",
        "log_dir": "logs",
        "backup_dir": "backups",
        "backup_interval_minutes": 60,
        "backup_keep": 3,
        "no_sound": False,
        "plain": True,
        "restart_limit": 0,
        "restart_delay_seconds": 5,
    }


def create_db(path, data, uid):
    # Exclusive creation, no overwrite. Same application schema, synthetic
    # employee only; the second physical UID is deliberately not registered.
    with path.open("xb"):
        pass
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript((ROOT / "app/database/schema_v1.sql").read_text(encoding="utf-8"))
        with conn:
            b, d, a, e, c, assignment = (str(uuid4()) for _ in range(6))
            conn.execute("INSERT INTO branches(branch_id,branch_code,name) VALUES(?,?,?)",
                         (b, data["branch_code"], "STEP16.3.7 isolated hardware test"))
            conn.execute("INSERT INTO devices(device_id,branch_id,device_code,name) VALUES(?,?,?,?)",
                         (d,b,data["device_code"],"Hardware test"))
            conn.execute("""INSERT INTO admin_users(admin_id,username,password_hash,display_name,is_active)
                          VALUES(?,?,?,?,0)""",(a,"hardware_test","disabled-test-only","Test"))
            conn.execute("""INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on)
                          VALUES(?,?,?,?,?)""",(e,b,"HW-A","테스트 직원 A","2020-01-01"))
            conn.execute("INSERT INTO rfid_cards(card_id,branch_id,uid,card_number) VALUES(?,?,?,?)",
                         (c,b,uid,"HW-A"))
            conn.execute("""INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,assigned_at,assigned_by)
                          VALUES(?,?,?,?,?,?)""",(assignment,b,c,e,100,a))


def prepare_run(registered, unregistered, *, base=None):
    a, u = map(normalize_uid, (registered, unregistered))
    if not validate_uid(a) or not validate_uid(u) or a == u:
        raise ValueError("Two distinct valid card UIDs are required (preserve leading zeroes).")
    base = Path(base if base is not None else TEST_ROOT)
    base.mkdir(parents=True, exist_ok=True)
    run_id = uuid4().hex[:12]
    run = base / run_id
    run.mkdir(exist_ok=False)
    for scenario in SCENARIOS:
        folder = run / scenario
        folder.mkdir()
        data = config_data(run_id, scenario)
        if scenario != "missing":
            create_db(folder / DB_NAME, data, a)
        with (folder / "cli_config.json").open("x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    # No raw card UIDs in manifests/reports. Marker written only after all
    # fixtures were prepared; a partially created run is not accepted.
    with (run / "hardware_test_manifest.json").open("x", encoding="utf-8") as f:
        json.dump({"kind": MARKER, "run_id":run_id, "prepared_at":datetime.now().isoformat(),
                   "scenarios":list(SCENARIOS)}, f, indent=2)
    return run.resolve()


def checked_run(run_dir, *, base=None):
    base = Path(base if base is not None else TEST_ROOT).resolve()
    run = Path(run_dir).expanduser().resolve()
    if run.parent != base or not re.fullmatch(r"[0-9a-f]{12}", run.name):
        raise ValueError("Only a generated hardware test run under the test root is accepted.")
    marker_path = run / "hardware_test_manifest.json"
    if marker_path.resolve() != marker_path or not marker_path.is_file():
        raise ValueError("Hardware test manifest is missing or redirected.")
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    if not isinstance(marker, dict) or marker.get("kind") != MARKER or marker.get("run_id") != run.name or marker.get("scenarios") != list(SCENARIOS):
        raise ValueError("Invalid hardware test manifest.")
    return run


def checked_scenario(run, scenario):
    if scenario not in SCENARIOS:
        raise ValueError("Unknown test scenario.")
    folder = run / scenario
    cfg_path, db = folder / "cli_config.json", folder / DB_NAME
    if folder.resolve() != folder or cfg_path.resolve() != cfg_path or db.resolve() != db:
        raise ValueError("Redirected test fixture path.")
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    expected = config_data(run.name, scenario)
    if raw != expected:
        raise ValueError("Test config was modified; prepare a fresh run instead.")
    if scenario != "missing":
        if not db.is_file() or db.stat().st_nlink != 1:
            raise ValueError("Test DB missing or has other hard links.")
        cfg = load_config(cfg_path)
        if cfg.db != db or cfg.logs != folder / "logs" or cfg.backups != folder / "backups":
            raise ValueError("Test paths do not match the generated fixture.")
        with closing(get_connection(db, read_only=True)) as conn:
            branches = [r[0] for r in conn.execute("SELECT branch_code FROM branches")]
            employees = [r[0] for r in conn.execute("SELECT employee_code FROM employees")]
        if branches != [expected["branch_code"]] or employees != ["HW-A"]:
            raise ValueError("Database is not the generated isolated test fixture.")
    return folder, db


def snapshot(db):
    with closing(get_connection(db, read_only=True)) as conn:
        conn.execute("BEGIN")
        try:
            events = [dict(r) for r in conn.execute("""SELECT event_id, outcome, reason,
                input_source, clock_quality, tagged_at FROM attendance_events ORDER BY rowid""")]
            records = [dict(r) for r in conn.execute("""SELECT r.record_id, e.employee_code, r.status,
                r.work_date, r.check_in_at, r.check_out_at, r.check_in_event_id, r.check_out_event_id, r.revision
                FROM attendance_records r JOIN employees e ON e.employee_id=r.employee_id
                ORDER BY r.rowid""")]
            integrity = [r[0] for r in conn.execute("PRAGMA integrity_check")] == ["ok"]
            fk = len(conn.execute("PRAGMA foreign_key_check").fetchall())
            return {"events":events, "records":records, "integrity_ok":integrity, "foreign_key_violations":fk}
        finally:
            conn.rollback()


def journal_state(db):
    return CrashJournal(db.with_name(db.name + ".rfid-cli-recovery.json")).read()


def operational_log(folder):
    p = folder / "logs" / "attendance.log"
    # The normal run produces only a few lines; rotation is not expected.
    return p.read_text(encoding="utf-8") if p.is_file() else ""


def verify(run_dir, scenario, *, step=8, base=None):
    """Evidence check, not a substitute for observing the physical GUI/reader."""
    run = checked_run(run_dir,base=base)
    folder, db = checked_scenario(run,scenario)
    failures = []
    def expect(condition, message):
        if not condition:
            failures.append(message)
    if scenario == "missing":
        expect(not db.exists(), "Missing DB must not have been created")
        return {"scenario":scenario,"evidence_pass":not failures,"failures":failures,
                "manual_required":"Observe exit code 11, no live GUI and no success indication."}
    if scenario == "normal" and step not in range(1,9):
        raise ValueError("Normal step must be 1..8.")
    s = snapshot(db)
    events, records = s["events"], s["records"]
    observed = [(e["outcome"],e["reason"]) for e in events]
    log = operational_log(folder)
    state = journal_state(db)
    expect(s["integrity_ok"] and s["foreign_key_violations"] == 0, "SQLite integrity or foreign key check failed")
    expect(all(e["input_source"] == "HID" and e["clock_quality"] in ("LOCAL","VERIFIED") for e in events),
           "Expected actual HID-mode events with valid system-clock quality")
    if scenario == "normal":
        expect(observed == NORMAL_EVENTS[:STEP_COUNTS[step-1]],"Unexpected event count, sequence or reason")
        expect(len(records) == 1, "Expected one attendance record for test employee A")
        if records:
            r = records[0]
            expect(r["employee_code"] == "HW-A", "Wrong employee")
            if events:
                expect(r["check_in_event_id"] == events[0]["event_id"],"Check-in event linkage mismatch")
                expect(r["check_in_at"] == events[0]["tagged_at"],"Check-in time mismatch")
            expect(r["work_date"] == local_datetime(r["check_in_at"]).date().isoformat(),"Wrong work date")
            if step <= 3:
                expect(r["status"] == "OPEN" and r["check_out_at"] is None and r["check_out_event_id"] is None
                       and r["revision"] == 1, "Record must remain OPEN / revision 1")
            else:
                expect(r["status"] == "COMPLETED" and r["check_out_at"] is not None
                       and r["revision"] == 2, "Record must remain COMPLETED / revision 2")
                if len(events) >= 3:
                    expect(r["check_out_event_id"] == events[2]["event_id"]
                           and r["check_out_at"] == events[2]["tagged_at"],"Check-out event/time linkage mismatch")
        skipped = [int(n) for n in re.findall(r"TAG_SKIPPED scan=(\d+) reason=NO_SELECTION\b",log)]
        committed = [int(n) for n in re.findall(r"TAG_COMMITTED scan=(\d+) ",log)]
        expect(skipped == [n for n in NORMAL_SKIPPED_SCANS if n<=step], "Missing/unexpected NO_SELECTION log scans")
        expect(committed == [n for n in NORMAL_COMMITTED_SCANS if n<=step], "Missing/unexpected committed log scans")
        expect(len(skipped) == STEP_SKIPS[step-1], "Wrong skipped-tag count")
        expect(state in ("IDLE","CLEAN"), "GUI did not acknowledge result or close normally")
        manual = "Observe button reset, expected screen message/color/sound and 10-second timeout."
    elif scenario == "overnight":
        expect(observed == [("CHECK_IN",None),("CHECK_OUT",None)], "Expected exactly CHECK_IN and CHECK_OUT")
        expect(len(records)==1,"Expected one overnight attendance record")
        if records:
            r=records[0]
            expect(r["status"]=="COMPLETED" and r["check_out_at"] is not None and r["revision"]==2,"Expected completed overnight record")
            if r["check_out_at"] is not None:
                start,end=local_datetime(r["check_in_at"]),local_datetime(r["check_out_at"])
                expect(start.date()<end.date() and 0 < r["check_out_at"]-r["check_in_at"] <= 57600,
                       "Expected actual KST midnight crossing within existing session policy")
                expect(r["work_date"]==start.date().isoformat(),"Work date must remain the check-in date")
                if len(events)==2:
                    expect((r["check_in_event_id"],r["check_out_event_id"])==(events[0]["event_id"],events[1]["event_id"])
                           and (r["check_in_at"],r["check_out_at"])==(events[0]["tagged_at"],events[1]["tagged_at"]),
                           "Overnight event linkage/time mismatch")
        expect(state=="CLEAN","Close the overnight GUI normally before checking")
        manual = "Observe real card check-in before midnight and check-out after midnight."
    elif scenario == "fault":
        expect(not events and not records,"Failed write-lock request must not create attendance data")
        expect("FAILURE code=DB_BUSY phase=PROCESS" in log,"Missing real DB_BUSY processing error")
        expect("TAG_COMMITTED" not in log,"Unexpected committed success/result log")
        expect(state=="IN_FLIGHT","Unknown/failed submission must retain recovery journal")
        manual = "Observe DB error, no green success or success beep, input blocked; close GUI."
    else:
        expect(not events and not records,"No attendance submissions expected for concurrency trial")
        expect(state=="CLEAN","Both accepted program sessions must close normally")
        expect("APP_START" in log and "frontend=GUI" in log,"Missing accepted GUI session log")
        # CLI's normal startup has no 'frontend=GUI'. Both blocked attempts
        # must be observed in the actual console (may occur before logger init).
        expect(any("APP_START" in line and "frontend=GUI" not in line for line in log.splitlines()),
               "Missing accepted CLI session log")
        manual = "Observe both duplicate launch attempts terminate with code 4 and no second live window."
    # No UID, name or free-text reasons from personal data (test fixture only).
    return {"scenario":scenario,"step":step if scenario=="normal" else None,
            "evidence_pass":not failures,"failures":failures,"journal":state,
            "events":events,"records":records,"integrity_ok":s["integrity_ok"],
            "foreign_key_violations":s["foreign_key_violations"],"manual_required":manual}


def hold_lock(run_dir, seconds=20, *, base=None):
    # Only the generated fault DB can be deliberately locked. Do not use the
    # launcher DB lock: that would test duplicate launch instead of DB_BUSY.
    if not 10 <= seconds <= 60:
        raise ValueError("Lock duration must be 10..60 seconds.")
    run = checked_run(run_dir,base=base)
    _,db = checked_scenario(run,"fault")
    with closing(get_connection(db)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            print(f"LOCK_HELD for {seconds}s; tag the registered test card now.",flush=True)
            time.sleep(seconds)
        finally:
            conn.rollback()
            print("LOCK_RELEASED (no data written).",flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare",help="Create a fresh isolated run; no overwrite")
    p.add_argument("--registered",required=True,help="UID of physical card A")
    p.add_argument("--unregistered",required=True,help="Different physical card U")
    p = sub.add_parser("verify",help="Check database and operational log evidence")
    p.add_argument("--run-dir",required=True)
    p.add_argument("--scenario",required=True,choices=SCENARIOS)
    p.add_argument("--step",type=int,choices=range(1,9),default=8)
    p = sub.add_parser("hold-lock",help="Intentionally hold the generated fault DB write reservation")
    p.add_argument("--run-dir",required=True)
    p.add_argument("--seconds",type=int,default=20)
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            run=prepare_run(args.registered,args.unregistered)
            print(f"RUN_DIR={run}")
            for s in SCENARIOS:
                print(f'{s}: python attendance_gui.py --config "{run/s/"cli_config.json"}" --no-auto-backup')
            return 0
        if args.command == "hold-lock":
            hold_lock(args.run_dir,args.seconds)
            return 0
        report=verify(args.run_dir,args.scenario,step=args.step)
        # Evidence checks don't certify the physical UI/USB interactions.
        print(json.dumps(report,ensure_ascii=False,indent=2))
        return 0 if report["evidence_pass"] else 1
    except KeyboardInterrupt:
        return 130
    except (OSError,sqlite3.Error,RuntimeError,ValueError) as exc:
        print(f"Hardware test error: {type(exc).__name__}: {exc}",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
