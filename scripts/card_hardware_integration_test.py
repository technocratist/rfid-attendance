"""STEP 20.14 isolated v8 RFID acceptance fixture and read-only DB checkpoints.

The four supplied UIDs identify physical test cards, not simulated DB records.
Only prepare writes the test DB; verify reads the DB and --confirm writes a
separate receipt after the operator has observed the physical/UI result.
No existing DB, config, deployment or scheduled task is modified.
"""
from collections import Counter
from contextlib import closing
import argparse
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from uuid import uuid4

from app.database.connection import get_connection
from app.database.schema_versions import supports_attendance_schema
from app.models.rfid_card import RfidCardInput, RfidCardError
from app.services.rfid_card_policy import uid_value

ROOT = Path(__file__).resolve().parents[1]
RUN_ROOT = ROOT / "data" / "card_hardware_tests"
DB_NAME = "attendance_hw.db"
CONFIG_NAME = "cli_config.json"
MANIFEST = "manifest.json"
RECEIPT = "checkpoints.json"
MARKER = "RFID-STEP20.14-v1"
EMPLOYEES = ("A", "B", "C", "D", "R")
CARD_TABLES = ("rfid_cards", "card_assignments", "rfid_card_incidents")
NO_CHANGE = {2, 3, 9, 10, 14, 20, 21, 23, 24, 25}


class AcceptanceError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise AcceptanceError(message)


def fingerprint(salt, value):
    return hashlib.sha256((salt + ":" + value).encode("utf-8")).hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode("utf-8")).hexdigest()


def config_for(run_id):
    return dict(db_path=DB_NAME, branch_code="HW20-" + run_id, device_code="HW-DEV",
                mode="HID", log_dir="logs", backup_dir="backups",
                backup_interval_minutes=60, backup_keep=3, no_sound=False,
                plain=True, restart_limit=0, restart_delay_seconds=5)


def write_json(path, value):
    # Atomic publish; use a unique temporary file in the same directory.
    temp = path.with_name("." + path.name + "-" + uuid4().hex)
    try:
        with temp.open("x", encoding="utf-8") as out:
            json.dump(value, out, ensure_ascii=False, indent=2)
            out.write("\n")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def plain_file(path):
    # Refuse symlinks and hardlinks; never follow a redirected fixture DB.
    require(path.is_file() and not path.is_symlink() and path.resolve() == path
            and path.stat().st_nlink == 1, "테스트 파일 경로가 올바르지 않습니다.")
    return path


def read_json(path):
    return json.loads(plain_file(path).read_text(encoding="utf-8"))


def prepare(uids, *, base=RUN_ROOT):
    require(set(uids) == set("ABCD"), "실제 카드 A~D의 UID가 필요합니다.")
    normalized = {key: uid_value(value) for key, value in uids.items()}
    require(len(set(normalized.values())) == 4, "서로 다른 실제 카드 4장이 필요합니다.")
    require(normalized["A"].startswith("0"), "카드 A는 선행 0이 있는 카드를 사용하세요.")
    base = Path(base).absolute()
    base.mkdir(parents=True, exist_ok=True)
    require(base.resolve() == base, "테스트 루트 경로가 변경되었습니다.")
    run_id = uuid4().hex[:12]
    run = base / run_id
    run.mkdir(exist_ok=False)
    salt = uuid4().hex
    # X is a synthetic spare for the retired-employee rejection test only.
    spare = uuid4().hex.upper()
    while spare in normalized.values():
        spare = uuid4().hex.upper()
    normalized["X"] = spare
    db = run / DB_NAME
    branch = config_for(run_id)["branch_code"]
    with closing(sqlite3.connect(db)) as conn:
        conn.executescript((ROOT / "app/database/schema_v8.sql").read_text(encoding="utf-8"))
        conn.execute("INSERT INTO branches(branch_id,branch_code,name) VALUES(?,?,?)",
                     (run_id, branch, "STEP20.14 hardware test ONLY"))
        conn.execute("INSERT INTO devices(device_id,branch_id,device_code,name) VALUES(?,?,?,?)",
                     ("HW-DEV", run_id, "HW-DEV", "Temporary RFID device"))
        for key in EMPLOYEES:
            retired = key == "R"
            conn.execute("""INSERT INTO employees(employee_id,branch_id,employee_code,name,
                hired_on,resigned_on,status,position,workplace_code)
                VALUES(?,?,?,?,?,?,?,?,?)""", ("hw-" + key, run_id, "HW-" + key,
                "테스트 직원 " + key, "2020-01-01", "2020-01-02" if retired else None,
                "RESIGNED" if retired else "ACTIVE", "계약직", "SS_GN1"))
        conn.execute("INSERT INTO rfid_cards(card_id,branch_id,uid,card_number) VALUES(?,?,?,?)",
                     ("hw-spare", run_id, spare, "HW-X"))
        conn.commit()
    write_json(run / CONFIG_NAME, config_for(run_id))
    # Store only salted fingerprints, not actual card UID strings in the manifest.
    write_json(run / MANIFEST, dict(marker=MARKER, run_id=run_id, salt=salt,
        uid_hashes={key: fingerprint(salt, uid) for key, uid in normalized.items()}))
    return run


def open_fixture(run, *, base=RUN_ROOT):
    base = Path(base).absolute()
    path = Path(run).absolute()
    require(base.resolve() == base and path.resolve() == path and path.parent == base
            and re.fullmatch("[0-9a-f]{12}", path.name) and path.is_dir(),
            "prepare가 생성한 RUN_DIR만 사용할 수 있습니다.")
    manifest = read_json(path / MANIFEST)
    require(manifest.get("marker") == MARKER and manifest.get("run_id") == path.name
            and isinstance(manifest.get("salt"), str)
            and set(manifest.get("uid_hashes", {})) == set("ABCDX"),
            "테스트 식별 정보가 일치하지 않습니다.")
    require(read_json(path / CONFIG_NAME) == config_for(path.name),
            "테스트 설정이 변경되었습니다.")
    db = plain_file(path / DB_NAME)
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = path / (DB_NAME + suffix)
        if sidecar.exists() or sidecar.is_symlink():
            plain_file(sidecar)
    return path, db, manifest


def rows(conn, table):
    return [dict(row) for row in conn.execute("SELECT * FROM " + table + " ORDER BY rowid")]


def collect(run, *, base=RUN_ROOT):
    path, db, manifest = open_fixture(run, base=base)
    with closing(get_connection(db, read_only=True)) as conn:
        conn.execute("BEGIN")
        require(conn.execute("PRAGMA user_version").fetchone()[0] == 8
                and supports_attendance_schema(conn), "v8 테스트 스키마가 필요합니다.")
        require([tuple(r) for r in conn.execute("SELECT branch_id,branch_code FROM branches")]
                == [(path.name, config_for(path.name)["branch_code"])],
                "테스트 지점 불일치")
        require([tuple(r) for r in conn.execute("SELECT device_id,branch_id,device_code FROM devices")]
                == [("HW-DEV", path.name, "HW-DEV")], "테스트 단말기 불일치")
        require([tuple(r) for r in conn.execute(
            "SELECT employee_id,employee_code,status FROM employees ORDER BY employee_code")]
                == [("hw-" + key, "HW-" + key, "RESIGNED" if key == "R" else "ACTIVE")
                    for key in EMPLOYEES], "테스트 직원 정보 불일치")
        require(conn.execute("PRAGMA integrity_check").fetchall()[0][0] == "ok"
                and not conn.execute("PRAGMA foreign_key_check").fetchall(),
                "DB 무결성 검사 실패")
        cards, assignments, incidents = (rows(conn, table) for table in CARD_TABLES)
        events, records = (rows(conn, table) for table in ("attendance_events", "attendance_records"))
        audits = [dict(r) for r in conn.execute("""SELECT * FROM audit_logs
            WHERE target_table IN ('rfid_cards','card_assignments','rfid_card_incidents')
            ORDER BY rowid""")]
        require(not conn.execute("SELECT 1 FROM attendance_records WHERE status NOT IN ('OPEN','COMPLETED')").fetchone(),
                "예상하지 않은 근태 상태")
        # Ensure real, non-system administration and valid audit actor IDs.
        admins = {r[0] for r in conn.execute("SELECT admin_id FROM admin_users")}
        for a in audits:
            require(a["actor_type"] == "ADMIN" and a["admin_id"] in admins, "감사 로그 관리자 불일치")
        conn.rollback()
    hashes = {value: key for key, value in manifest["uid_hashes"].items()}
    def alias(uid):
        return hashes.get(fingerprint(manifest["salt"], uid or ""), "?")
    card_keys = {}
    actual_cards = {}
    for c in cards:
        key = alias(c["uid"])
        require(key != "?" and c["card_number"] == "HW-" + key and key not in actual_cards,
                "카드 UID/관리 번호가 준비 정보와 다릅니다.")
        card_keys[c["card_id"]] = key
        actual_cards[key] = c["status"]
    assignments_by_id = {a["assignment_id"]: a for a in assignments}
    for audit_row in audits:
        table, target, reason = (audit_row["target_table"], audit_row["target_id"], audit_row["reason"])
        if table == "rfid_cards":
            require(target in card_keys and audit_row["action"] ==
                    ("CREATE" if reason == "RFID_CARD_CREATED" else "UPDATE"),
                    "카드 감사 로그 대상/작업 불일치")
        elif table == "card_assignments":
            require(target in assignments_by_id and audit_row["action"] ==
                    ("RETURN" if reason in ("RFID_CARD_REVOKED", "RFID_CARD_REASSIGNED_RETURN",
                                             "RFID_CARD_INCIDENT_RETURN") else "ASSIGN"),
                    "할당 감사 로그 대상/작업 불일치")
        else:
            raise AcceptanceError("예상하지 않은 사고 테이블 직접 감사 이벤트")
    history = []
    for a in assignments:
        require(a["assigned_by"] in admins and a["assigned_at"] >= 0, "할당 관리자/시각 누락")
        if a["returned_at"] is not None:
            require(a["returned_by"] in admins and a["returned_at"] >= a["assigned_at"]
                    and bool(a["return_reason"]), "회수 관리자/시각/사유 누락")
        else:
            require(a["returned_by"] is None and a["return_reason"] is None, "유효 할당 상태 오류")
        history.append([card_keys[a["card_id"]], a["employee_id"].removeprefix("hw-"),
                        a["returned_at"] is None])
    event_list = []
    by_event = {e["event_id"]: e for e in events}
    for e in events:
        a = assignments_by_id.get(e["assignment_id"])
        key = alias(e["normalized_uid"])
        require(key != "?" and e["input_source"] == "HID" and e["clock_quality"] != "SUSPECT",
                "예상하지 않은 RFID 입력 또는 시각 상태")
        require(uid_value(e["raw_uid"]) == e["normalized_uid"],
                "원본 UID가 예상 값과 다릅니다. 리더기 출력 형식을 확인하세요.")
        if a:
            require(card_keys[a["card_id"]] == key and e["tagged_at"] >= a["assigned_at"]
                    and (a["returned_at"] is None or e["tagged_at"] <= a["returned_at"]),
                    "이벤트의 카드 할당 이력 불일치")
        event_list.append([key, e["outcome"], e["reason"],
                           a["employee_id"].removeprefix("hw-") if a else None])
    record_list = []
    completed = {}
    used_successful_events = set()
    for r in records:
        first = by_event.get(r["check_in_event_id"])
        require(first and first["outcome"] == "CHECK_IN"
                and assignments_by_id[first["assignment_id"]]["employee_id"] == r["employee_id"]
                and first["tagged_at"] == r["check_in_at"], "출근 기록-이벤트 연결 오류")
        used_successful_events.add(first["event_id"])
        last = by_event.get(r["check_out_event_id"])
        if r["status"] == "COMPLETED":
            require(last and last["outcome"] == "CHECK_OUT"
                    and assignments_by_id[last["assignment_id"]]["employee_id"] == r["employee_id"]
                    and last["tagged_at"] == r["check_out_at"] >= r["check_in_at"],
                    "퇴근 기록-이벤트 연결 오류")
            used_successful_events.add(last["event_id"])
            completed[r["record_id"]] = digest(r)
        else:
            require(r["check_out_event_id"] is None and r["check_out_at"] is None,
                    "미퇴근 기록 상태 오류")
        record_list.append([r["employee_id"].removeprefix("hw-"), r["status"]])
    require(used_successful_events == {e["event_id"] for e in events
            if e["outcome"] in ("CHECK_IN","CHECK_OUT")}, "연결되지 않은 성공 이벤트")
    incident_list = []
    for i in incidents:
        old = assignments_by_id.get(i["assignment_id"])
        new = assignments_by_id.get(i["replacement_assignment_id"])
        require(old and old["card_id"] == i["card_id"] and old["returned_at"] == i["reported_at"]
                and i["reported_by"] in admins and bool(i["reason"]), "사고 이력 연결 오류")
        if new:
            require(old["employee_id"] == new["employee_id"], "대체 카드의 직원 불일치")
        incident_list.append([card_keys[i["card_id"]], i["status"],
                              card_keys[new["card_id"]] if new else None])
    return dict(cards=actual_cards, history=history, events=event_list, records=record_list,
                incidents=incident_list, audit=dict(Counter(a["reason"] for a in audits)),
                event_hashes=[digest(e) for e in events], completed=completed,
                closed={a["assignment_id"]:digest(a) for a in assignments if a["returned_at"] is not None},
                audit_hashes=[digest(a) for a in audits],
                card_ids={key: cid for cid,key in card_keys.items()},
                assignment_origins={a["assignment_id"]:digest({k:v for k,v in a.items()
                    if k not in ("returned_at","returned_by","return_reason")}) for a in assignments},
                business=digest([cards, assignments, incidents, events, records, audits]))


def expected(step):
    """Cumulative expected independent state. No outcomes inferred from actual DB."""
    cards = {"X": "ENABLED"}
    history, events, records, incidents = [], [], [], []
    audit = Counter()
    def register(*keys):
        for k in keys:
            cards[k] = "ENABLED"
            audit["RFID_CARD_CREATED"] += 1
    def assign(k, emp, action="RFID_CARD_ASSIGNED"):
        history.append([k, emp, True]); audit[action] += 1
    def release(k, action="RFID_CARD_REVOKED"):
        next(a for a in history if a[0] == k and a[2])[2] = False
        audit[action] += 1
    def tag(k, outcome, reason=None, emp=None):
        events.append([k,outcome,reason,emp])
        if outcome == "CHECK_IN": records.append([emp,"OPEN"])
        if outcome == "CHECK_OUT":
            next(r for r in reversed(records) if r == [emp,"OPEN"])[1] = "COMPLETED"
    def pair(k, emp):
        tag(k,"CHECK_IN",emp=emp); tag(k,"CHECK_OUT",emp=emp)
    def state(k, status, event):
        cards[k] = status; audit[event] += 1
    def incident(k, status):
        release(k,"RFID_CARD_INCIDENT_RETURN")
        state(k,status,"RFID_CARD_" + status)
        incidents.append([k,status,None])
    if step >= 1: register("A")
    if step >= 4: register("B"); assign("A","A")
    if step >= 5: tag("A","CHECK_IN",emp="A")
    if step >= 6: tag("A","CHECK_OUT",emp="A")
    if step >= 7: tag("C","UNREGISTERED","CARD_NOT_FOUND")
    if step >= 8: tag("B","INACTIVE","CARD_UNASSIGNED")
    if step >= 11: release("A")
    if step >= 12: tag("A","INACTIVE","CARD_UNASSIGNED")
    if step >= 13:
        assign("A","A"); release("A","RFID_CARD_REASSIGNED_RETURN")
        assign("A","B","RFID_CARD_REASSIGNED"); pair("A","B")
    if step >= 15:
        state("A","DISABLED","RFID_CARD_DEACTIVATED"); tag("A","INACTIVE","CARD_DISABLED")
    if step >= 16:
        state("A","ENABLED","RFID_CARD_ACTIVATED"); pair("A","B")
    if step >= 17:
        incident("A","LOST"); tag("A","INACTIVE","CARD_LOST")
    if step >= 18:
        register("C","D"); assign("C","C"); assign("D","D")
        for k,status in (("C","DAMAGED"),("D","DEFECTIVE")):
            incident(k,status); tag(k,"INACTIVE","CARD_"+status)
    if step >= 19:
        assign("B","B","RFID_CARD_REPLACEMENT_ASSIGNED")
        incidents[0][2] = "B"; pair("B","B")
    if step >= 22: pair("B","B")
    return dict(cards=cards, history=history, events=events, records=records,
                incidents=incidents, audit=dict(audit))


def rollback_probe():
    """Real service fault injection on a NEW disposable DB only.
    Abort the audit INSERT after the assignment row was inserted.
    Both the pending assignment and its audit must roll back.
    """
    import secrets
    from app.services.auth_service import AuthService
    from app.services.admin_session_access import AdminSessionAccess
    from app.services.rfid_card_service import RfidCardService
    with tempfile.TemporaryDirectory(prefix="rfid20-rollback-") as folder:
        base = Path(folder).resolve()
        run = prepare(dict(A="0001", B="0002", C="0003", D="0004"), base=base)
        db = run / DB_NAME
        auth = AuthService(db, config_for(run.name)["branch_code"], require_role_schema=True)
        pw = secrets.token_urlsafe(24)
        auth.register_first_admin("rollback-admin","Rollback Admin",pw,pw)
        access = AdminSessionAccess(auth, auth.login("rollback-admin",pw))
        svc = RfidCardService(access)
        card = svc.register(RfidCardInput("0001","HW-A"))
        before = collect(run, base=base)
        with closing(get_connection(db)) as conn:
            conn.execute("""CREATE TRIGGER test_abort_card_audit BEFORE INSERT ON audit_logs
                WHEN NEW.reason='RFID_CARD_ASSIGNED'
                BEGIN SELECT RAISE(ABORT,'STEP20 controlled fault'); END""")
        try:
            try:
                svc.assign(card.card_id,"hw-A")
            except (sqlite3.IntegrityError, RfidCardError) as exc:
                require("STEP20 controlled fault" in str(exc) or
                        any("STEP20 controlled fault" in str(c) for c in (exc.__cause__, exc.__context__) if c is not None),
                        "예상하지 않은 실패 원인")
            else:
                raise AcceptanceError("유도한 감사 로그 실패가 발생하지 않았습니다.")
            require(collect(run, base=base) == before, "할당/감사 로그 롤백 실패")
            with closing(get_connection(db)) as conn:
                conn.execute("DROP TRIGGER test_abort_card_audit")
            assignment = svc.assign(card.card_id,"hw-A")
            require(assignment.employee_id == "hw-A", "롤백 후 정상 재시도 실패")
        finally:
            auth.logout()


def verify(run, step, *, confirm=False, base=RUN_ROOT):
    require(type(step) is int and 1 <= step <= 25, "단계 번호는 1~25입니다.")
    path, _, _ = open_fixture(run, base=base)
    receipt_file = path / RECEIPT
    previous = read_json(receipt_file) if receipt_file.exists() or receipt_file.is_symlink() else None
    if previous:
        require(previous.get("marker") == MARKER and previous.get("run_id") == path.name,
                "검증 기록 불일치")
    last_step = previous["step"] if previous else 0
    require(step == last_step + 1, f"다음 검증 단계는 {last_step + 1}입니다.")
    actual = collect(path, base=base)
    for key, value in expected(step).items():
        require(actual[key] == value, f"STEP {step:02d} {key} 불일치: 예상 상태와 다릅니다.")
    if previous:
        old = previous["snapshot"]
        for key in ("event_hashes","audit_hashes"):
            require(actual[key][:len(old[key])] == old[key], "이전 이벤트/감사 로그 변경 또는 유실")
        for key in ("completed","closed","card_ids","assignment_origins"):
            require(all(actual[key].get(k) == v for k,v in old[key].items()), "이전 확정 기록/할당 이력 변경 또는 유실")
        if step in NO_CHANGE:
            require(actual["business"] == old["business"], "변경 금지 단계에서 DB 변경 감지")
    if step == 23:
        rollback_probe()
    if confirm:
        # Confirmation is an operator attestation, not proof of physical RFID.
        write_json(receipt_file, dict(marker=MARKER, run_id=path.name, step=step,
            verified_steps=list(range(1, step+1)), snapshot=actual,
            operator_attested=True))
    return actual


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("prepare", help="Create a new isolated test DB/config")
    for key in "abcd":
        p.add_argument("--"+key, required=True, help="Actual UID (quoted string)")
    v = sub.add_parser("verify", help="Read-only DB checkpoint; --confirm records operator observation")
    v.add_argument("--run-dir", required=True)
    v.add_argument("--step", type=int, required=True)
    v.add_argument("--confirm", action="store_true")
    sub.add_parser("rollback-test", help="Fault injection using a separate temporary DB")
    args = parser.parse_args(argv)
    try:
        if args.action == "prepare":
            print(prepare({key:getattr(args,key.lower()) for key in "ABCD"}))
        elif args.action == "rollback-test":
            rollback_probe()
            print("ROLLBACK_OK: separate disposable v8 DB")
        else:
            verify(args.run_dir,args.step,confirm=args.confirm)
            print(f"STEP {args.step:02d}: DB evidence PASS; " +
                  ("operator confirmation recorded" if args.confirm else "not recorded (use --confirm after observing UI)"))
            if args.step == 25 and args.confirm:
                print("25/25 checkpoints recorded. Hardware observations are operator attestations.")
    except (AcceptanceError, RfidCardError, OSError, RuntimeError, ValueError, sqlite3.Error, KeyError, TypeError) as exc:
        # Avoid leaking raw UID values or SQL errors that may include data.
        message = str(exc) if isinstance(exc, AcceptanceError) else type(exc).__name__
        print(f"TEST_ERROR: {message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
