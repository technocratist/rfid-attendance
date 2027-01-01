"""STEP 22-A PART 2: actual v9 transactions, authorized previews and RFID."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import date
from threading import Event
from unittest.mock import patch
import unittest

from app.database.connection import get_connection
from app.models.auth import SessionRequired
from app.models.employment_term import (EmploymentTermInput,EmploymentTermConflict,
    EmploymentTermStateError,EmploymentTermUnavailable,EmploymentTermValidationError)
from app.models.employee import EmployeeStateError
from app.models.variable_schedule import VariableShift
from app.models.work_schedule import (WeekdayTemplate,WorkScheduleInput,WorkScheduleConflict,
    WorkScheduleNotFound,WorkScheduleUnavailable,WorkScheduleValidationError)
from app.repositories.employment_term_repository import EmploymentTermRepository
from app.repositories.work_schedule_repository import WorkScheduleRepository
from app.services.employment_term_service import EmploymentTermService
from app.services.employee_service import EmployeeService
from app.services.schedule_generation_service import ScheduleGenerationService
from app.services.schedule_sync_policy import ScheduleSyncPolicy
from app.services.schedule_generation_policy import expand
from test_admin_attendance_query import QueryFixture,ts

# Current date is deterministic. No dependence on the test PC's wall clock.
TODAY=date(2027,1,1)
PATTERN=(WeekdayTemplate(0,540,900,720,780),WeekdayTemplate(6,1140,1560))
DATA=EmploymentTermInput("2027-01-01","2027-02-01",12000,"FIXED",
    12*3600,2,conditions_confirmed=1,weekday_templates=PATTERN)
CHANGED=replace(DATA,weekday_templates=(WeekdayTemplate(1,540,840),),
                weekly_contract_days=1,weekly_contract_seconds=5*3600)
FRIDAY=replace(DATA,weekday_templates=(WeekdayTemplate(4,540,840),),
                weekly_contract_days=1,weekly_contract_seconds=5*3600)


class SyncTests(QueryFixture):
    VERSION=9
    def setUp(self):
        super().setUp()
        self.employee("e")
        self.employee("f")
        self.second_branch()
        self.contracts=EmploymentTermService(self.access)
        self.schedules=ScheduleGenerationService(self.access)
        self.people=EmployeeService(self.access)
        clock=patch("app.services.schedule_sync_policy.today_kst",return_value=TODAY)
        clock.start();self.addCleanup(clock.stop)
        clock=patch("app.services.schedule_sync_policy.capture_clock",return_value=(ts("2027-01-01 12:00"),100))
        clock.start();self.addCleanup(clock.stop)

    def active(self,employee="e"):
        with closing(get_connection(self.db,read_only=True)) as conn:
            return WorkScheduleRepository(conn).search("b",employee_id=employee,status="PLANNED",limit=500).items

    def raw_term(self,data=DATA,employee="e",ident="raw"):
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            t=EmploymentTermRepository(conn).insert("b",employee,ident,data)
            conn.commit()
            return t

    def manual(self,day="2027-01-04",start="09:00",end="15:00",*,employee="e",ident="manual",
               source="MANUAL",kind="CONTRACTED",term_id=None,breaks=0,bounds=None):
        s,e=ts(day+" "+start),ts(day+" "+end)
        if e<=s:e+=86400
        b0,b1=(None,None) if bounds is None else bounds
        input=WorkScheduleInput(day,s,e,breaks,e-s-breaks if kind=="CONTRACTED" else 0,
            schedule_kind=kind,source=source,term_id=term_id,break_start_at=b0,break_end_at=b1)
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            result=WorkScheduleRepository(conn).insert("b",employee,ident,input)
            conn.commit()
            return result

    def test_registration_preview_read_only_and_idempotent_generation(self):
        preview=self.contracts.preview_register("e",DATA)
        self.assertEqual(preview.plan.counts["ADD"],9)
        self.assertEqual(self.query("SELECT count(*) FROM employment_terms"),[(0,)])
        self.assertEqual(self.active(),())
        t=self.contracts.register("e",DATA,expected_preview=preview)
        rows=self.active()
        self.assertEqual(len(rows),9)
        self.assertTrue(all(s.term_id==t.term_id and s.source=="GENERATED" for s in rows))
        sunday=rows[0]
        self.assertEqual(sunday.work_date,"2027-01-03")
        self.assertEqual(sunday.end_at,ts("2027-01-04 02:00"))
        monday=rows[1]
        self.assertEqual((monday.planned_break_seconds,monday.contracted_seconds),(3600,18000))
        self.assertEqual(monday.break_start_at,ts("2027-01-04 12:00"))
        self.assertEqual(rows[-1].work_date,"2027-01-31")
        p=self.schedules.preview("e","2027-01-01","2027-01-31")
        self.assertEqual(p.counts["KEEP"],9)
        r=self.schedules.apply("e","2027-01-01","2027-01-31",expected=p)
        self.assertEqual(r.created_ids,())
        self.assertEqual(self.active(),rows)
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs WHERE target_table='work_schedules'"),[(9,)])

    def test_uniform_legacy_and_variable_cross_month(self):
        uniform=replace(DATA,weekday_templates=(),work_weekday_mask=1,
            work_start_minute=1080,work_end_minute=1440,break_start_minute=1200,break_end_minute=1230,
            daily_scheduled_seconds=21600,daily_break_seconds=1800,
            weekly_contract_seconds=19800,weekly_contract_days=1)
        t=self.contracts.register("e",uniform)
        self.assertEqual(len(self.active()),4)
        self.assertEqual(self.active()[0].contracted_seconds,19800)
        data=EmploymentTermInput("2027-01-28","2027-02-05",12300,"VARIABLE",
           conditions_confirmed=1,variable_shifts=(VariableShift("2027-01-31",1320,1560,1440,1470),
                                                VariableShift("2027-02-02",540,780)))
        self.contracts.register("f",data)
        rows=self.active("f")
        self.assertEqual([s.work_date for s in rows],["2027-01-31","2027-02-02"])
        self.assertEqual(rows[0].end_at,ts("2027-02-01 02:00"))
        self.assertEqual(rows[0].break_start_at,ts("2027-02-01 00:00"))
        self.assertEqual(rows[0].contracted_seconds,12600)

    def test_incomplete_contract_and_explicit_backfill(self):
        data=replace(DATA,effective_from="2026-12-20",effective_to="2027-01-05")
        t=self.contracts.register("e",data)
        self.assertEqual([r.work_date for r in self.active()],["2027-01-03","2027-01-04"])
        p=self.schedules.preview("e","2026-12-27","2026-12-28")
        self.assertEqual(p.counts["ADD"],2)
        self.schedules.apply("e","2026-12-27","2026-12-28",expected=p)
        self.assertEqual(len(self.active()),4)
        self.contracts.register("f",replace(DATA,weekday_templates=(),conditions_confirmed=0))
        self.assertEqual(self.active("f"),())

    def test_unbounded_horizon_and_explicit_extension(self):
        t=self.contracts.register("e",replace(FRIDAY,effective_to=None))
        self.assertEqual(len(self.active()),53)
        p=self.schedules.preview("e","2028-01-01","2028-01-31")
        self.assertEqual(p.counts["ADD"],4)
        self.schedules.apply("e","2028-01-01","2028-01-31",expected=p)
        self.assertEqual(len(self.active()),57)
        with self.assertRaises(WorkScheduleValidationError):
            self.schedules.preview("e","2027-01-01","2028-02-01")
        with self.assertRaises(WorkScheduleValidationError):
            self.schedules.preview("e","2027-02-01","2027-01-01")

    def test_successor_reconciles_previously_extended_dates(self):
        t=self.contracts.register("e",replace(FRIDAY,effective_to=None))
        day="2029-02-02"
        p=self.schedules.preview("e",day,day)
        self.schedules.apply("e",day,day,expected=p)
        old=next(s for s in self.active() if s.work_date==day)
        data=replace(FRIDAY,effective_from="2027-02-01",effective_to=None,
                     weekday_templates=(WeekdayTemplate(4,600,900),))
        p=self.contracts.preview_renew(t.term_id,data,expected=t)
        new=self.contracts.renew(t.term_id,data,expected=t,expected_preview=p)
        rows=[s for s in self.active() if s.work_date==day]
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0].term_id,new.term_id)
        self.assertEqual(rows[0].start_at,ts(day+" 10:00"))
        self.assertEqual(self.query("SELECT status FROM work_schedules WHERE schedule_id=?",
                                    (old.schedule_id,)),[("CANCELLED",)])

    def test_contract_split_preserves_prior_rows_and_recreates_successor(self):
        t=self.contracts.register("e",DATA)
        old=self.active()
        change=replace(CHANGED,effective_from="2027-01-18")
        p=self.contracts.preview_change(t.term_id,change,expected=t)
        self.assertEqual(p.plan.counts["CANCEL"],4)
        self.assertEqual(p.plan.counts["ADD"],2)
        self.assertEqual(self.active(),old)
        new=self.contracts.change(t.term_id,change,expected=t,expected_preview=p)
        rows=self.active()
        self.assertEqual([s for s in rows if s.term_id==t.term_id],list(old[:5]))
        self.assertEqual([s.work_date for s in rows if s.term_id==new.term_id],["2027-01-19","2027-01-26"])
        self.assertEqual(self.contracts.get(t.term_id).effective_to,"2027-01-18")
        self.assertEqual(self.query("SELECT count(*) FROM work_schedules WHERE status='CANCELLED'"),[(4,)])
        self.integrity()

    def test_same_term_correction_retains_history_and_idempotence(self):
        t=self.contracts.register("e",DATA)
        old=self.active()
        data=replace(DATA,weekday_templates=(WeekdayTemplate(0,600,960,720,780),PATTERN[1]))
        p=self.contracts.preview_update(t.term_id,data,expected=t)
        self.assertEqual(p.plan.counts["CHANGE"],4)
        updated=self.contracts.update(t.term_id,data,expected=t,expected_preview=p)
        self.assertEqual(updated.term_id,t.term_id)
        new=self.active()
        self.assertEqual([s for s in new if s.work_date in {x.work_date for x in old if x.work_date.endswith(("03","10","17","24","31"))}],
                         [s for s in old if s.work_date.endswith(("03","10","17","24","31"))])
        self.assertEqual(self.query("SELECT count(*) FROM work_schedules WHERE status='CANCELLED'"),[(4,)])
        self.assertEqual(self.contracts.update(updated.term_id,data,expected=updated),updated)

    def test_renew_gap_and_open_ended_closure(self):
        t=self.contracts.register("e",replace(FRIDAY,effective_to=None))
        newdata=replace(CHANGED,effective_from="2027-02-01",effective_to="2027-03-01")
        p=self.contracts.preview_renew(t.term_id,newdata,expected=t)
        new=self.contracts.renew(t.term_id,newdata,expected=t,expected_preview=p)
        self.assertEqual(self.contracts.get(t.term_id).effective_to,"2027-02-01")
        self.assertEqual(len(self.active()),9) # 5 Fridays in Jan + 4 Tuesdays in Feb
        t2=self.contracts.renew(new.term_id,replace(CHANGED,effective_from="2027-04-01",effective_to="2027-05-01"),expected=new)
        self.assertEqual(self.contracts.get(new.term_id).effective_to,"2027-03-01")
        self.assertFalse(any(s.work_date.startswith("2027-03") for s in self.active()))

    def test_cross_term_boundary_and_sunday_wrap_conflicts(self):
        self.raw_term(replace(DATA,effective_from="2026-12-01",effective_to="2027-01-04"))
        early=replace(DATA,effective_from="2027-01-04",
            weekday_templates=(WeekdayTemplate(0,60,360),),
            weekly_contract_days=1,weekly_contract_seconds=5*3600)
        with self.assertRaises(EmploymentTermStateError):
            self.contracts.register("e",early)
        invalid=replace(DATA,weekday_templates=(WeekdayTemplate(0,60,360),PATTERN[1]),
                        weekly_contract_seconds=12*3600)
        with self.assertRaises(EmploymentTermValidationError):
            self.contracts.register("f",invalid)
        self.assertEqual(self.active(),())

    def test_manual_match_preserved_and_conflicting_manual_blocks(self):
        old=self.manual(breaks=3600,bounds=(ts("2027-01-04 12:00"),ts("2027-01-04 13:00")))
        t=self.contracts.register("e",DATA)
        self.assertEqual(len(self.active()),9)
        self.assertIn(old,self.active())
        p=self.schedules.preview("e","2027-01-01","2027-01-31")
        self.assertEqual(p.counts["PROTECTED"],1)
        m=self.manual(employee="f",ident="manual2",start="10:00",end="16:00")
        p=self.contracts.preview_register("f",DATA)
        self.assertFalse(p.plan.can_apply)
        with self.assertRaises(EmploymentTermStateError):
            self.contracts.register("f",DATA,expected_preview=p)
        self.assertEqual(self.active("f"),(m,))
        self.assertEqual(self.contracts.history("f").total,0)

    def test_manual_extra_nonoverlap_and_adjacent_night_conflict(self):
        extra=self.manual(day="2027-01-04",start="16:00",end="18:00",kind="EXTRA")
        self.contracts.register("e",DATA)
        self.assertIn(extra,self.active())
        night=self.manual(day="2027-01-04",start="01:00",end="03:00",employee="f",ident="night")
        p=self.contracts.preview_register("f",DATA)
        self.assertFalse(p.plan.can_apply)
        self.assertTrue(any("INTERVAL_CONFLICT" in c.reasons for c in p.plan.changes))

    def test_confirmed_attendance_blocks_correction_without_mutation(self):
        t=self.contracts.register("e",DATA)
        before=self.active()
        self.record("r","e",ts("2027-01-04 09:00"),ts("2027-01-04 15:00"),confirmed=True)
        p=self.contracts.preview_update(t.term_id,CHANGED,expected=t)
        self.assertFalse(p.plan.can_apply)
        self.assertTrue(any("ATTENDANCE_EXISTS" in c.reasons for c in p.plan.changes))
        with self.assertRaises(EmploymentTermStateError):
            self.contracts.update(t.term_id,CHANGED,expected=t,expected_preview=p)
        self.assertEqual(self.active(),before)
        self.assertEqual(self.contracts.get(t.term_id),t)
        self.assertEqual(self.query("SELECT count(*) FROM attendance_records WHERE employee_id='e'"),[(1,)])

    def test_reviewed_day_and_reviewed_event_protect(self):
        t=self.raw_term()
        self.write("""INSERT INTO work_day_status(day_status_id,employee_id,work_date,day_type,attendance_status,reviewed_at,reviewed_by)
            VALUES('d','e','2027-01-04','CONTRACTED','ABSENT',1,?)""",(self.owner.admin_id,))
        self.assign("e",self.owner.admin_id)
        self.event("ev",tagged=ts("2027-01-10 19:01"),outcome="REVIEW",assignment="as")
        self.write("""INSERT INTO attendance_event_reviews(review_id,event_id,admin_id,resolution,reason)
             VALUES('rev','ev',?,'NOTE','fixture')""",(self.owner.admin_id,))
        p=self.schedules.preview("e","2027-01-01","2027-01-31")
        self.assertTrue(any("DAY_REVIEWED" in c.reasons for c in p.changes))
        self.assertTrue(any("EVENT_REVIEWED" in c.reasons for c in p.changes))
        self.assertFalse(p.can_apply)

    def test_final_payroll_protects_new_schedules(self):
        self.raw_term()
        self.write("""INSERT INTO payroll(payroll_id,branch_id,employee_id,period_start,period_end,
            calc_rule_version,input_snapshot_json)
            VALUES('p','b','e','2027-01-01','2027-02-01','test','{}')""")
        self.write("UPDATE payroll SET status='FINAL',finalized_at=1,finalized_by=? WHERE payroll_id='p'",(self.owner.admin_id,))
        p=self.schedules.preview("e","2027-01-01","2027-01-31")
        self.assertEqual(p.counts["BLOCKED"],9)
        self.assertTrue(all("FINAL_PAYROLL" in c.reasons for c in p.changes))
        with self.assertRaises(WorkScheduleConflict):
            self.schedules.apply("e","2027-01-01","2027-01-31",expected=p)

    def test_linked_substitution_blocks_contract_change(self):
        t=self.contracts.register("e",DATA)
        original=next(s for s in self.active() if s.work_date=="2027-01-04")
        substitute=self.manual(employee="f",ident="sub",start="09:00",end="11:00",kind="EXTRA")
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            WorkScheduleRepository(conn).link_substitution("b","link",original.schedule_id,substitute.schedule_id,reason="fixture",admin_id=self.owner.admin_id)
            conn.commit()
        p=self.contracts.preview_update(t.term_id,CHANGED,expected=t)
        self.assertTrue(any("SUBSTITUTION_LINKED" in c.reasons for c in p.plan.changes))
        with self.assertRaises(EmploymentTermStateError):
            self.contracts.update(t.term_id,CHANGED,expected=t)
        self.assertIn(original,self.active())

    def test_retirement_and_logical_delete_cancel_only_allowed_days(self):
        t=self.contracts.register("e",DATA)
        e=self.people.get("e")
        changed=self.people.update("e",replace(e.as_input(),status="RESIGNED",resigned_on="2027-01-10"),expected_revision=e.revision)
        self.assertEqual([s.work_date for s in self.active()],["2027-01-03","2027-01-04","2027-01-10"])
        self.assertEqual(self.query("SELECT count(*) FROM work_schedules WHERE status='CANCELLED'"),[(6,)])
        self.people.delete("e",expected_revision=changed.revision)
        self.assertEqual(self.active(),())
        self.assertEqual(self.query("SELECT count(*) FROM employment_terms"),[(1,)])
        self.assertEqual(self.query("SELECT count(*) FROM work_schedules"),[(9,)])

    def test_retirement_manual_confirmation_and_rollback(self):
        t=self.contracts.register("e",DATA)
        extra=self.manual(day="2027-01-12",kind="EXTRA")
        e=self.people.get("e")
        old=self.active()
        with self.assertRaisesRegex(EmployeeStateError,"MANUAL_REVIEW_REQUIRED"):
            self.people.update("e",replace(e.as_input(),resigned_on="2027-01-10"),expected_revision=e.revision)
        self.assertEqual(self.people.get("e"),e)
        self.assertEqual(self.active(),old)
        with self.assertRaises(EmployeeStateError):
            self.people.delete("e",expected_revision=e.revision)
        self.assertEqual(self.active(),old)

    def test_past_schedule_read_only_after_backfill(self):
        self.raw_term(replace(DATA,effective_from="2026-12-01"))
        p=self.schedules.preview("e","2026-12-28","2026-12-28")
        self.schedules.apply("e","2026-12-28","2026-12-28",expected=p)
        t=self.contracts.get("raw")
        p=self.contracts.preview_update(t.term_id,replace(CHANGED,effective_from=t.effective_from),expected=t)
        self.assertTrue(any("PAST_SCHEDULE" in c.reasons for c in p.plan.changes))
        with self.assertRaises(EmploymentTermStateError):
            self.contracts.update(t.term_id,replace(CHANGED,effective_from=t.effective_from),expected=t)

    def test_audit_failure_rolls_back_contract_and_all_schedules(self):
        t=self.contracts.register("e",DATA)
        old=self.active()
        before=self.query("SELECT count(*) FROM audit_logs")
        self.write("""CREATE TRIGGER reject_schedule_audit BEFORE INSERT ON audit_logs
              WHEN NEW.target_table='work_schedules' AND NEW.action='CREATE'
              BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        with self.assertRaises(EmploymentTermUnavailable):
            self.contracts.update(t.term_id,CHANGED,expected=t)
        self.assertEqual(self.contracts.get(t.term_id),t)
        self.assertEqual(self.active(),old)
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs"),before)
        self.assertEqual(self.query("SELECT count(*) FROM work_schedules WHERE status='CANCELLED'"),[(0,)])

    def test_stale_preview_after_rfid_tag_and_branch_guard(self):
        self.raw_term(FRIDAY)
        self.assign("e",self.owner.admin_id)
        p=self.schedules.preview("e","2027-01-01","2027-01-01")
        self.assertEqual(p.counts["ADD"],1)
        r=self.tag(ts("2027-01-01 09:00"),100,"CHECK_IN")
        self.assertEqual(r.outcome,"CHECK_IN")
        with self.assertRaises(WorkScheduleConflict):
            self.schedules.apply("e","2027-01-01","2027-01-01",expected=p)
        self.assertEqual(self.active(),())
        self.assertEqual(self.query("SELECT count(*) FROM attendance_records"),[(2,)]) # second branch fixture
        with self.assertRaises(WorkScheduleNotFound):
            self.schedules.preview("foreign","2027-01-01","2027-01-02")

    def test_stale_contract_preview_and_session(self):
        p=self.contracts.preview_register("e",DATA)
        self.manual(start="10:00",end="16:00")
        with self.assertRaises(EmploymentTermConflict):
            self.contracts.register("e",DATA,expected_preview=p)
        self.assertEqual(self.contracts.history("e").total,0)
        self.access.auth.logout()
        with self.assertRaises(SessionRequired):
            self.schedules.preview("e","2027-01-01","2027-01-31")

    def test_concurrent_rfid_waits_for_atomic_schedule_transaction(self):
        self.raw_term(FRIDAY)
        self.assign("e",self.owner.admin_id)
        p=self.schedules.preview("e","2027-01-01","2027-01-01")
        entered=Event(); release=Event(); tag_entered=Event()
        original=ScheduleSyncPolicy.create_phase
        def hold(sync,plan,cancelled=()):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("test timeout")
            return original(sync,plan,cancelled)
        def do_tag():
            tag_entered.set()
            return self.tag(ts("2027-01-01 09:00"),100,"CHECK_IN")
        with patch.object(ScheduleSyncPolicy,"create_phase",hold),ThreadPoolExecutor(max_workers=2) as pool:
            future=pool.submit(self.schedules.apply,"e","2027-01-01","2027-01-01",expected=p)
            try:
                self.assertTrue(entered.wait(5))
                tag=pool.submit(do_tag)
                self.assertTrue(tag_entered.wait(2))
                self.assertFalse(tag.done())
            finally:
                release.set()
            self.assertEqual(len(future.result(timeout=10).created_ids),1)
            self.assertEqual(tag.result(timeout=10).outcome,"CHECK_IN")
        self.assertEqual(len(self.active()),1)
        self.integrity()


class OldVersionTests(QueryFixture):
    VERSION=8
    def test_v8_contract_api_unchanged_schedule_unavailable(self):
        self.employee("e")
        svc=EmploymentTermService(self.access)
        data=replace(DATA,weekday_templates=(),conditions_confirmed=0)
        svc.register("e",data)
        self.assertEqual(self.query("SELECT count(*) FROM work_schedules"),[(0,)])
        with self.assertRaises(WorkScheduleUnavailable):
            ScheduleGenerationService(self.access).preview("e","2027-01-01","2027-01-31")

if __name__=="__main__":
    unittest.main()
