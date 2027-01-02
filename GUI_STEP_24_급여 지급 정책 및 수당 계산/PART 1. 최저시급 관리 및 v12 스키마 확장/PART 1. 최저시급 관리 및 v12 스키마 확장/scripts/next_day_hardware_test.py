"""Read-only check of the latest pair or optional isolated USB HID rehearsal."""
import argparse
from contextlib import closing
import getpass
import json
from pathlib import Path
import re
import tempfile
import time

from app.database.connection import get_connection
from app.infrastructure.system_clock import local_datetime
from app.services.next_day_checkin_policy import ROLLOVER


def verify(db, branch, code):
    with closing(get_connection(db, read_only=True)) as c:
        if c.execute("PRAGMA user_version").fetchone()[0] not in (11, 12):
            raise ValueError("v11 or v12 required")
        rows = c.execute("""SELECT r.work_date,r.status,r.missing_checkout,r.check_out_at,
            r.record_id,e.input_source,e.outcome,e.reason,r.review_reason,e.tagged_at,
            r.check_in_at,r.check_out_event_id
            FROM attendance_records r JOIN employees p ON p.employee_id=r.employee_id
            JOIN branches b ON b.branch_id=r.branch_id
            LEFT JOIN attendance_events e ON e.event_id=r.check_in_event_id
            WHERE b.branch_code=? AND p.employee_code=? AND r.status<>'VOID'
            ORDER BY r.check_in_at DESC""",(branch,code)).fetchall()
        if len(rows)<2:
            return False
        new,old=rows[:2]
        if not (old[0]<new[0] and tuple(old[1:4])==("REVIEW",1,None) and
                old[8]==ROLLOVER and old[11] is None and tuple(new[1:4])==("OPEN",0,None)
                and tuple(new[5:8])==("HID","CHECK_IN",ROLLOVER) and new[9]==new[10]
                and sum(r[1]=="OPEN" for r in rows)==1):
            return False
        link=c.execute("""SELECT after_json FROM audit_logs WHERE actor_type='SYSTEM'
            AND target_table='attendance_records' AND action='CREATE' AND target_id=?
            AND reason=?""",(new[4],ROLLOVER)).fetchone()
        return bool(link and json.loads(link[0]).get("previous_record_id")==old[4])


def prepare(uid,now,root=None):
    if not re.fullmatch("[0-9]{10}",uid):
        raise ValueError("10 ASCII digits required")
    folder=Path(tempfile.mkdtemp(prefix="rfid-next-day-",dir=root)).resolve()
    db=folder/"demo.db"
    start=now-now%60
    schema=Path(__file__).resolve().parents[1]/"app/database/schema_v11.sql"
    import sqlite3
    with closing(sqlite3.connect(db)) as c:
        c.executescript(schema.read_text(encoding="utf-8"))
        with c:
            c.execute("INSERT INTO branches(branch_id,branch_code,name) VALUES('b','BR','Demo')")
            c.execute("INSERT INTO devices(device_id,branch_id,device_code,name) VALUES('d','b','DEV','Demo')")
            c.execute("""INSERT INTO admin_users(admin_id,username,password_hash,display_name,role)
                VALUES('seed','seed','!','Seed','SUPER_ADMIN')""")
            c.execute("""INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on,workplace_code)
                VALUES('a','b','001','테스트 직원','2020-01-01','SS_GN1')""")
            c.execute("""INSERT INTO rfid_cards(card_id,branch_id,uid,card_number,status)
                VALUES('c','b',?,'001','ENABLED')""",(uid,))
            c.execute("""INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,
                assigned_at,assigned_by) VALUES('as','b','c','a',1,'seed')""")
            for i,t in enumerate((start-86400,start)):
                day=local_datetime(t).date().isoformat()
                c.execute("""INSERT INTO work_schedules(schedule_id,employee_id,work_date,
                    start_at,end_at,contracted_seconds) VALUES(?,'a',?,?,?,21600)""",
                    (str(i),day,t,t+21600))
                if not i:
                    c.execute("""INSERT INTO attendance_records(record_id,branch_id,employee_id,
                        work_date,check_in_at,status) VALUES('old','b','a',?,?,'OPEN')""",(day,t))
    cfg=folder/"demo.json"
    cfg.write_text(json.dumps(dict(db_path=db.name,branch_code="BR",device_code="DEV",mode="HID")),
                   encoding="utf-8")
    return cfg


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    sub.add_parser("prepare")
    check=sub.add_parser("verify")
    check.add_argument("--db",required=True)
    check.add_argument("--branch-code",default="BR")
    check.add_argument("--employee-code",required=True)
    args=parser.parse_args()
    if args.command=="prepare":
        print(prepare(getpass.getpass("Scan demo card (10 digits + Enter): "),int(time.time())))
    elif verify(args.db,args.branch_code,args.employee_code):
        print("PASS: previous REVIEW + current OPEN + HID event + system audit")
    else:
        raise SystemExit("FAIL: expected pair not found. Verify immediately after check-in.")
