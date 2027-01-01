"""STEP 22-A PART 1: real v8/v9 SQL, repository and compatibility acceptance."""
from contextlib import closing
from dataclasses import replace
from datetime import date, timedelta
import json
from pathlib import Path
import sqlite3
from time import perf_counter
import unittest
from unittest.mock import patch

from app.database.admin_roles_migration import MigrationError, integrity
from app.database.connection import get_connection
from app.database.schema_versions import supports_attendance_schema, work_schedule_schema_complete
from app.database.work_schedule_migration import check_migration,migrate
from app.models.work_schedule import WeekdayTemplate,WorkScheduleInput,WorkScheduleConflict,WorkScheduleNotFound,WorkScheduleValidationError,WorkScheduleUnavailable
from app.models.employment_term import EmploymentTermInput,EmploymentTermValidationError,EmploymentTermUnavailable
from app.models.variable_schedule import VariableShift
from app.models.attendance_query import AttendanceQueryCriteria
from app.models.rfid_card import RfidCardInput
from app.repositories.employment_term_repository import EmploymentTermRepository
from app.repositories.audit_repository import AuditRepository
from app.models.audit import AuditActor
from app.services.audit_service import AuditService
from app.repositories.work_schedule_repository import WorkScheduleRepository
from app.repositories.attendance_query_repository import AttendanceQueryRepository
from app.services.employment_term_service import EmploymentTermService
from app.services.employee_service import EmployeeService
from app.services.rfid_card_service import RfidCardService
from app.services.dashboard_service import DashboardService
from app.services.backup_service import create_snapshot
from scripts.windows_autostart import check_config, instance_lock
from test_admin_attendance_query import QueryFixture, ts, AS_OF
from test_admin_employment_terms import PROFILE

# 5h Mon + 7h Sun night, total 12h (the Sunday shift ends Monday 02:00).
PATTERN=(WeekdayTemplate(0,540,900,720,780),WeekdayTemplate(6,1140,1560))
TERM=EmploymentTermInput("2026-01-01","2027-12-31",12000,"FIXED",12*3600,2,
                         conditions_confirmed=1,weekday_templates=PATTERN)
LEGACY=EmploymentTermInput("2026-01-01","2027-12-31",12000,"FIXED",5*3600,1,
             daily_scheduled_seconds=6*3600,daily_break_seconds=3600,conditions_confirmed=1,
             work_weekday_mask=1,work_start_minute=540,work_end_minute=900,
             break_start_minute=720,break_end_minute=780)


class MigrationTests(QueryFixture):
    def test_backup_preserves_all_original_table_columns_and_values(self):
        self.employee("e")
        self.employee("variable")
        self.record("r","e",ts("2026-12-25 09:00"),ts("2026-12-25 13:00"))
        self.event("ev")
        self.write("INSERT INTO attendance_event_reviews(review_id,event_id,record_id,admin_id,resolution,reason) VALUES('rev','ev','r',?,'NOTE','fixture')",(self.owner.admin_id,))
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            EmploymentTermRepository(conn).insert("b","e","legacy",LEGACY)
            EmploymentTermRepository(conn).insert("b","variable","variable-term",
                EmploymentTermInput("2026-01-01","2027-12-31",12000,"VARIABLE",
                   conditions_confirmed=1,variable_shifts=(VariableShift("2026-12-25",1320,1560,1410,1440),)))
            conn.execute("""INSERT INTO work_schedules(schedule_id,employee_id,work_date,start_at,end_at,contracted_seconds)
                VALUES('legacy-day','e','2026-12-25',?,?,14400)""",(ts("2026-12-25 09:00"),ts("2026-12-25 13:00")))
            conn.commit()
        def dump(path, columns=None):
            with closing(get_connection(path,read_only=True)) as conn:
                if columns is None:
                    columns={r[0]:tuple(c[1] for c in conn.execute(f'PRAGMA table_info("{r[0]}")'))
                            for r in conn.execute("SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
                return columns,{t:[tuple(r) for r in conn.execute('SELECT '+','.join('"'+c+'"' for c in cols)+' FROM "'+t+'" ORDER BY rowid')]
                                for t,cols in columns.items()}
        columns,before=dump(self.db)
        self.assertEqual(check_migration(self.db),(8,1))
        r=migrate(self.db)
        self.assertTrue(r.migrated)
        self.assertEqual(dump(r.backup,columns)[1],before)
        self.assertEqual(dump(self.db,columns)[1],before)
        self.assertEqual(self.query("PRAGMA user_version",db=r.backup),[(8,)])
        self.assertEqual(self.query("PRAGMA user_version"),[(9,)])
        self.assertEqual(self.query("SELECT source,revision,term_id FROM work_schedules"),[("LEGACY",1,None)])
        self.assertEqual(self.query("SELECT count(*) FROM work_schedule_templates"),[(0,)])
        with closing(get_connection(self.db)) as conn:
            integrity(conn,version=9)
            self.assertEqual(EmploymentTermRepository(conn).weekday_templates("b","legacy"),
                 (WeekdayTemplate(0,540,900,720,780),))
            self.assertEqual(EmploymentTermRepository(conn).get("b","variable-term").variable_shifts,
                       (VariableShift("2026-12-25",1320,1560,1410,1440),))
        self.assertFalse(migrate(self.db).migrated)
        self.assertEqual(check_migration(self.db),(9,1))

    def test_rollback_after_ddl_and_backup(self):
        self.employee("e")
        from app.database.work_schedule_migration import _apply_schema
        def fail(conn):
            _apply_schema(conn)
            raise RuntimeError("forced failure")
        with patch("app.database.work_schedule_migration._apply_schema",side_effect=fail):
            with self.assertRaises(RuntimeError): migrate(self.db)
        self.assertEqual(self.query("PRAGMA user_version"),[(8,)])
        self.assertEqual(self.query("SELECT count(*) FROM sqlite_schema WHERE name IN ('work_schedule_templates','ix_event_reviews_record')"),[(0,)])
        backup=list(self.folder.glob("*.pre_v9_*.db"))
        self.assertEqual(len(backup),1)
        self.assertEqual(self.query("PRAGMA user_version",db=backup[0]),[(8,)])

    def test_legacy_overlap_no_silent_merge(self):
        self.employee("e")
        for ident,a,b in (("a",9,12),("b",11,13)):
            self.write("INSERT INTO work_schedules(schedule_id,employee_id,work_date,start_at,end_at,contracted_seconds) VALUES(?,'e','2026-12-25',?,?,0)",
                       (ident,ts(f"2026-12-25 {a:02}:00"),ts(f"2026-12-25 {b:02}:00")))
        with self.assertRaises(MigrationError): check_migration(self.db)
        with self.assertRaises(MigrationError): migrate(self.db)
        self.assertEqual(self.query("SELECT count(*) FROM work_schedules"),[(2,)])
        self.assertEqual(self.query("PRAGMA user_version"),[(8,)])

    def test_partial_v9_and_unsupported_version_rejected(self):
        self.write("CREATE INDEX ix_event_reviews_record ON attendance_event_reviews(record_id)")
        with self.assertRaises(MigrationError): check_migration(self.db)
        self.write("DROP INDEX ix_event_reviews_record")
        self.write("PRAGMA user_version=7")
        with self.assertRaises(MigrationError): check_migration(self.db)

    def test_launcher_lock_prevents_apply(self):
        from scripts.windows_autostart import AlreadyRunning
        with instance_lock(self.db.with_name(self.db.name+".rfid-launcher.lock")):
            with self.assertRaises(AlreadyRunning): migrate(self.db)
        self.assertEqual(self.query("PRAGMA user_version"),[(8,)])


class StorageTests(QueryFixture):
    VERSION=9

    def setUp(self):
        super().setUp()
        clock=patch("app.services.schedule_sync_policy.today_kst",return_value=date(2027,1,1))
        clock.start();self.addCleanup(clock.stop)
        self.employee("e")
        self.employee("f")
        self.write("INSERT INTO branches(branch_id,branch_code,name) VALUES('x','X','X')")
        self.employee("x",branch="x")

    def test_templates_term_snapshot_historical_and_audit(self):
        svc=EmploymentTermService(self.access)
        term=svc.register("e",TERM)
        self.assertEqual(term.weekday_templates,PATTERN)
        audit=json.loads(self.query("SELECT after_json FROM audit_logs WHERE target_table='employment_terms'")[0][0])
        self.assertEqual([r["weekday"] for r in audit["weekday_templates"]],[0,6])
        with closing(get_connection(self.db)) as conn:
            repo=EmploymentTermRepository(conn)
            self.assertEqual(repo.weekday_templates("b",term.term_id),PATTERN)
            self.assertIsNone(repo.weekday_templates("x",term.term_id))
            self.assertEqual(repo.applicable_many("b",["e"],"2026-10-01")[0]["e"],term)
        changed=replace(TERM,effective_from="2027-02-01",weekday_templates=(WeekdayTemplate(1,540,840),),
                        weekly_contract_days=1,weekly_contract_seconds=5*3600)
        successor=svc.change(term.term_id,changed,expected=term)
        with closing(get_connection(self.db)) as conn:
            repo=EmploymentTermRepository(conn)
            history=repo.template_history("b","e").items
            self.assertEqual(history[0],successor)
            self.assertEqual(history[1].effective_to,"2027-02-01")
            self.assertEqual(history[1].weekday_templates,PATTERN)

    def test_template_rollback_and_sql_guards(self):
        svc=EmploymentTermService(self.access)
        with self.assertRaises(EmploymentTermValidationError):
            svc.register("e",replace(TERM,weekly_contract_seconds=999))
        with self.assertRaises(EmploymentTermValidationError):
            svc.register("e",replace(TERM,weekday_templates=(WeekdayTemplate(0,30,330),PATTERN[1])))
        self.assertEqual(self.query("SELECT count(*) FROM employment_terms"),[(0,)])
        self.write("""CREATE TRIGGER reject_weekday_audit BEFORE INSERT ON audit_logs
            WHEN NEW.target_table='employment_terms' BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        with self.assertRaises(EmploymentTermUnavailable):
            svc.register("e",TERM)
        self.assertEqual(self.query("SELECT count(*) FROM employment_terms"),[(0,)])
        self.assertEqual(self.query("SELECT count(*) FROM work_schedule_templates"),[(0,)])
        self.write("DROP TRIGGER reject_weekday_audit")
        term=svc.register("e",TERM)
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("INSERT INTO work_schedule_templates(term_id,weekday,work_start_minute,work_end_minute) VALUES(?,0,800,900)",(term.term_id,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("UPDATE work_schedule_templates SET work_start_minute=30 WHERE term_id=? AND weekday=0",(term.term_id,))
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo=EmploymentTermRepository(conn)
            with patch.object(repo,"_insert_weekdays",side_effect=RuntimeError("forced")):
                with self.assertRaises(RuntimeError): repo.update("b",term.term_id,TERM,expected=term)
            self.assertEqual(repo.get("b",term.term_id),term)
            conn.commit()

    def test_work_schedule_crud_scope_overlap_and_cancel(self):
        with closing(get_connection(self.db)) as conn:
            repo=WorkScheduleRepository(conn)
            day=WorkScheduleInput("2026-12-31",ts("2026-12-31 22:00"),ts("2027-01-01 03:00"),3600,14400,
                          break_start_at=ts("2027-01-01 00:00"),break_end_at=ts("2027-01-01 01:00"))
            with self.assertRaises(RuntimeError): repo.insert("b","e","s",day)
            conn.execute("BEGIN IMMEDIATE")
            with self.assertRaises(WorkScheduleNotFound): repo.insert("x","e","s",day)
            record=repo.insert("b","e","s",day)
            self.assertEqual(record.planned_net_seconds,14400)
            self.assertIsNone(repo.get("x","s"))
            self.assertEqual(repo.search("b",employee_id="e",start_date="2026-12-31",end_date="2026-12-31").items,(record,))
            colliding=WorkScheduleInput("2027-01-01",ts("2027-01-01 02:00"),ts("2027-01-01 04:00"))
            self.assertEqual(repo.conflicts("b","e",colliding.start_at,colliding.end_at),(record,))
            with self.assertRaises(WorkScheduleConflict): repo.insert("b","e","duplicate",colliding)
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("""INSERT INTO work_schedules(schedule_id,employee_id,work_date,start_at,end_at,contracted_seconds)
                    VALUES('raw','e','2027-01-01',?,?,0)""",(colliding.start_at,colliding.end_at))
            adjacent=replace(colliding,start_at=ts("2027-01-01 03:00"))
            repo.insert("b","e","adjacent",adjacent)
            updated=repo.update("b","s",replace(day,note="changed"),expected=record)
            self.assertEqual(updated.revision,2)
            with self.assertRaises(WorkScheduleConflict): repo.cancel("b","s",expected=record)
            cancelled=repo.cancel("b","s",expected=updated)
            self.assertEqual(cancelled.status,"CANCELLED")
            repo.insert("b","e","replacement",day)
            with self.assertRaises(sqlite3.IntegrityError): conn.execute("DELETE FROM work_schedules WHERE schedule_id='s'")
            conn.commit()

    def test_link_substitution_and_constraints(self):
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo=WorkScheduleRepository(conn)
            a=WorkScheduleInput("2026-12-25",ts("2026-12-25 09:00"),ts("2026-12-25 13:00"),contracted_seconds=14400)
            b=replace(a,schedule_kind="EXTRA",contracted_seconds=0)
            original=repo.insert("b","e","original",a)
            substitute=repo.insert("b","f","substitute",b)
            repo.insert("x","x","other",b)
            with self.assertRaises(WorkScheduleNotFound):
                repo.link_substitution("b","bad","original","other",reason="test",admin_id=self.owner.admin_id)
            audit=AuditService(conn,"b",AuditActor.admin(self.owner.admin_id))
            with audit.track("work_schedule_substitutions","link","CREATE","대타 연결"):
                link=repo.link_substitution("b","link","original","substitute",reason="test",admin_id=self.owner.admin_id)
            snapshot=AuditRepository(conn).snapshot("b","work_schedule_substitutions","link")
            self.assertEqual(snapshot.public["replacement_schedule_id"],"substitute")
            self.assertNotIn("reason",snapshot.public)
            self.assertEqual(AuditRepository(conn).snapshot("b","work_schedules","original").public["revision"],1)

            self.assertEqual(repo.substitutions("b","original",active_only=True),(link,))
            self.assertIsNone(repo.get_substitution("x","link"))
            with self.assertRaises(WorkScheduleConflict):
                repo.link_substitution("b","dup","original","substitute",reason="test",admin_id=self.owner.admin_id)
            with self.assertRaises(WorkScheduleConflict): repo.cancel("b","substitute",expected=substitute)
            repo.cancel_substitution("b","link",expected=link,admin_id=self.owner.admin_id)
            self.assertEqual(repo.cancel("b","substitute",expected=substitute).status,"CANCELLED")
            self.assertEqual(repo.get_substitution("b","link").status,"CANCELLED")
            conn.commit()

    def test_generated_contract_period_and_break_checks(self):
        # Isolate the PART 1 raw repository constraints from PART 2 automatic
        # contract registration, which now creates future schedule rows.
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            term=EmploymentTermRepository(conn).insert("b","e","raw-term",TERM)
            conn.commit()
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo=WorkScheduleRepository(conn)
            a=WorkScheduleInput("2026-12-25",ts("2026-12-25 09:00"),ts("2026-12-25 13:00"),contracted_seconds=14400,
                   term_id=term.term_id,source="GENERATED")
            with self.assertRaises(WorkScheduleValidationError): repo.insert("b","f","wrong",a)
            with self.assertRaises(WorkScheduleValidationError): repo.insert("b","e","bad",replace(a,break_start_at=a.start_at))
            s=repo.insert("b","e","planned",a)
            self.assertEqual(repo.search("b",term_id=term.term_id).items,(s,))
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE employment_terms SET effective_to='2026-12-24' WHERE term_id=?",(term.term_id,))
            conn.commit()

    def test_v9_existing_services_and_validation(self):
        self.assertEqual(check_config(self.db,"BR","DEV"),self.db.resolve())
        emp=EmployeeService(self.access).register(replace(PROFILE,employee_code="E99"))
        card=RfidCardService(self.access).register(RfidCardInput("0001234567","999"))
        self.assertEqual(RfidCardService(self.access).uid_for_copy(card.card_id),"0001234567")
        self.assertEqual(EmploymentTermService(self.access).register(emp.employee_id,LEGACY).as_input(),LEGACY)
        with patch.object(RfidCardService,"_now",return_value=(ts("2026-12-25 08:00"),"2026-12-25")):
            RfidCardService(self.access).assign(card.card_id,emp.employee_id)
        at=ts("2026-12-25 09:00")
        self.assertEqual(self.tag(at,100,"CHECK_IN").outcome,"CHECK_IN")
        self.assertEqual(self.tag(at+3600,3700,"CHECK_OUT").outcome,"CHECK_OUT")
        self.assertEqual(self.service.search().total,1)
        self.assertEqual(DashboardService(self.db,self.access.auth,now=lambda:at+3600).load().check_out_today,1)
        self.assertEqual(create_snapshot(self.db,self.folder/"backups").snapshot.schema_version,9)
        with closing(get_connection(self.db)) as conn:
            self.assertTrue(supports_attendance_schema(conn))
        self.write("DROP INDEX ix_event_reviews_record")
        with closing(get_connection(self.db)) as conn:
            self.assertFalse(supports_attendance_schema(conn))
            with self.assertRaises(WorkScheduleUnavailable): WorkScheduleRepository(conn)


class ScaleTests(QueryFixture):
    def test_month_14400_records_review_index_result_equivalence_and_speed(self):
        # 60 staff, 240 weekday shifts each across a complete calendar year.
        # One review per record. Use real STEP 21 filter, summary, and pagination
        # on v8, then migrate (including independent backup) and repeat on v9.
        days=[]
        d=date(2026,1,1)
        while d.year==2026:
            if d.weekday()<5: days.append(d.isoformat())
            d+=timedelta(days=1)
        # Evenly distribute 240 of the year's 261 weekdays over the full year.
        days=[days[i*len(days)//240] for i in range(240)]
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.executemany("""INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on,workplace_code)
                               VALUES(?,'b',?,?,'2026-01-01','SS_GN1')""",
                             ((f"s{i}",f"E{i:03}",f"fixture{i}") for i in range(60)))
            records=[]; events=[]; reviews=[]
            for i in range(60):
                for j,day in enumerate(days):
                    key=f"{i}-{j}"; start=ts(day+" 09:00")
                    records.append((key,f"s{i}",day,start,start+8*3600))
                    events.append(("ev"+key,start))
                    reviews.append(("rev"+key,"ev"+key,key,self.owner.admin_id))
            conn.executemany("""INSERT INTO attendance_records(record_id,branch_id,employee_id,work_date,
               check_in_at,check_out_at,status) VALUES(?,'b',?,?,?,?,'COMPLETED')""",records)
            conn.executemany("""INSERT INTO attendance_events(event_id,branch_id,device_id,raw_uid,tagged_at,outcome)
                VALUES(?,'b','d','fixture',?,'REVIEW')""",events)
            conn.executemany("""INSERT INTO attendance_event_reviews(review_id,event_id,record_id,admin_id,resolution,reason)
                VALUES(?,?,?,?,'NOTE','fixture')""",reviews)
            conn.commit()
        self.assertEqual(self.query("SELECT count(*) FROM attendance_records"),[(14400,)])
        def month():
            start=perf_counter()
            result=[]; summaries=[]
            with closing(get_connection(self.db,read_only=True)) as conn:
                conn.execute("BEGIN")
                repo=AttendanceQueryRepository(conn)
                plan=tuple(r[3] for r in conn.execute("EXPLAIN QUERY PLAN SELECT * FROM attendance_event_reviews WHERE record_id=?",("0-0",)))
                offset=0
                while True:
                    q=AttendanceQueryCriteria(start_date="2026-12-01",end_date="2026-12-31",limit=500,offset=offset)
                    rows,summary=repo.page("b",q,AS_OF,24*3600)
                    result.extend(tuple(r) for r in rows)
                    summaries.append(tuple(summary))
                    offset+=len(rows)
                    if offset>=summary["record_count"]: break
            return result,summaries,plan,perf_counter()-start
        old,old_summary,old_plan,old_sec=month()
        migrate(self.db)
        new,new_summary,new_plan,new_sec=month()
        self.assertEqual(old,new)
        self.assertEqual(old_summary,new_summary)
        self.assertFalse(any("ix_event_reviews_record" in s for s in old_plan))
        self.assertTrue(any("ix_event_reviews_record" in s for s in new_plan))
        print(f"BENCHMARK: 14400 records/reviews, month={len(new)} rows, v8={old_sec:.3f}s, v9={new_sec:.3f}s, exact=True",flush=True)
        self.assertLessEqual(new_sec,2.0)


if __name__=="__main__":
    unittest.main()
