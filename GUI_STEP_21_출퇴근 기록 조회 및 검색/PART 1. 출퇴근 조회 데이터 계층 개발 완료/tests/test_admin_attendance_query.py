"""STEP 21 PART 1 acceptance — real SQLite v8; no display or HID device."""
from contextlib import closing
from dataclasses import asdict, replace
from datetime import datetime
from unittest.mock import patch

from app.database.connection import get_connection
from app.infrastructure.system_clock import KST, local_datetime
from app.models.auth import AuthError, SessionRequired
from app.models.attendance_query import (
    AttendanceQueryCriteria as Q, AttendanceEventCriteria as E, AttendanceStatus as S,
    AttendanceQueryValidationError, AttendanceQueryPermissionDenied,
    AttendanceQueryNotFound, AttendanceQueryUnavailable,
)
from app.repositories.attendance_query_repository import AttendanceQueryRepository
from app.repositories.attendance_event_query_repository import AttendanceEventQueryRepository
from app.services.attendance_query_service import AttendanceQueryService
from app.services.admin_session_access import AdminSessionAccess
from test_admin_employee_management import Fixture
from test_admin_login import PASSWORD, NEW_PASSWORD


def ts(value):
    return int(datetime.fromisoformat(value).replace(tzinfo=KST).timestamp())


DAY = ts("2026-12-25 00:00:00")
AS_OF = ts("2027-01-05 00:00:00")


class QueryFixture(Fixture):
    VERSION = 8

    def setUp(self):
        super().setUp()
        self.owner, self.access = self.setup_admin()
        self.as_of = AS_OF
        self.service = AttendanceQueryService(self.access, now=lambda: self.as_of)

    def employee(self, ident, name=None, code=None, workplace="SS_GN1", branch="b"):
        self.write("""INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on,workplace_code)
            VALUES(?,?,?,?,'2026-01-01',?)""",
            (ident,branch,code or ident,name or ident,workplace))

    def record(self, ident, employee, start, end=None, *, branch="b", work_date=None,
               status=None, reason=None, confirmed=False, check_in_event=None, check_out_event=None):
        self.write("""INSERT INTO attendance_records(record_id,branch_id,employee_id,work_date,
             check_in_at,check_out_at,status,review_reason,confirmed_at,confirmed_by,
             check_in_event_id,check_out_event_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
             (ident,branch,employee,work_date or local_datetime(start).date().isoformat(),
              start,end,status or ("OPEN" if end is None else "COMPLETED"),reason,
              AS_OF if confirmed else None,self.owner.admin_id if confirmed else None,
              check_in_event,check_out_event))

    def add_break(self, ident, record, seconds, start=None):
        self.write("""INSERT INTO break_records(break_id,record_id,start_at,end_at,duration_seconds,source)
            VALUES(?,?,?,?,?,'MANUAL')""",(ident,record,start,None if start is None else start+seconds,seconds))

    def event(self, ident, *, tagged=DAY, outcome="UNREGISTERED", reason="CARD_NOT_FOUND",
              uid="0009876543", raw=None, assignment=None, branch="b", device="d",
              quality="LOCAL", source="HID"):
        self.write("""INSERT INTO attendance_events(event_id,branch_id,device_id,assignment_id,
            raw_uid,normalized_uid,tagged_at,outcome,reason,clock_quality,input_source)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (ident,branch,device,assignment,uid if raw is None else raw,uid,tagged,outcome,reason,quality,source))

    def second_branch(self):
        self.write("INSERT INTO branches(branch_id,branch_code,name) VALUES('x','OTHER','Other')")
        self.write("INSERT INTO devices(device_id,branch_id,device_code,name) VALUES('xd','x','XDEV','Other')")
        self.employee("foreign",branch="x")
        self.record("foreign-record","foreign",DAY,DAY+3600,branch="x")
        self.event("foreign-event",branch="x",device="xd")

    def manager(self):
        member = self.access.register_additional_admin("manager","Manager",NEW_PASSWORD,NEW_PASSWORD)
        self.access.set_admin_active(member.admin_id,is_active=True)
        auth = self.auth()
        access = AdminSessionAccess(auth,auth.login("manager",NEW_PASSWORD))
        return member,access,AttendanceQueryService(access,now=lambda:self.as_of)

    def rows(self, query=Q()):
        return {r.record_id:r for r in self.service.search(query).items}


class RecordTests(QueryFixture):
    def test_empty_result_and_null_totals(self):
        p=self.service.search()
        self.assertEqual(p.total,0)
        self.assertEqual(p.items,())
        self.assertEqual(set(asdict(p.statistics).values()),{0})
        self.assertEqual(self.service.statistics_by_employee(),())

    def test_multiple_breaks_aggregate_once_and_preserve_seconds(self):
        self.employee("a")
        self.record("r","a",DAY+8*3600,DAY+17*3600+1)
        self.add_break("b1","r",1800,DAY+12*3600)
        self.add_break("b2","r",1201)
        p=self.service.search()
        r=p.items[0]
        self.assertEqual((r.gross_seconds,r.break_seconds,r.worked_seconds),(32401,3001,29400))
        self.assertEqual((r.break_count,r.untimed_breaks,r.worked_text),(2,1,"8:10:00"))
        self.assertEqual((p.statistics.record_count,p.statistics.work_day_count,p.statistics.worked_seconds),(1,1,29400))

    def test_cross_midnight_uses_stored_work_date_not_checkout_day(self):
        self.employee("a")
        self.record("night","a",DAY+22*3600,DAY+26*3600)
        self.add_break("b1","night",1800,DAY+24*3600)
        r=self.service.search(Q(start_date="2026-12-25",end_date="2026-12-25")).items[0]
        self.assertEqual((r.check_in_text,r.check_out_text,r.worked_seconds),("22:00:00","익일 02:00:00",12600))
        self.assertEqual(self.service.search(Q(start_date="2026-12-26",end_date="2026-12-26")).total,0)

    def test_same_employee_day_multiple_sessions_and_full_summary(self):
        self.employee("a",code="002")
        self.employee("b",code="001")
        for ident,employee,start,end in (("1","a",8,9),("2","a",10,12),("3","b",13,17)):
            self.record(ident,employee,DAY+start*3600,DAY+end*3600)
        p=self.service.search(Q(limit=1,sort_by="worked_seconds",descending=False))
        self.assertEqual([r.record_id for r in p.items],["1"])
        self.assertEqual((p.total,p.statistics.employee_count,p.statistics.work_day_count,p.statistics.worked_seconds),
                         (3,2,2,7*3600))
        self.assertEqual(self.service.search(Q(limit=1,offset=1,sort_by="worked_seconds",descending=False)).items[0].record_id,"2")
        self.assertEqual(self.service.search(Q(limit=1,offset=20)).statistics,p.statistics)
        groups=self.service.statistics_by_employee(Q(limit=1,offset=20))
        self.assertEqual([(g.employee_id,g.statistics.record_count,g.statistics.work_day_count,g.statistics.worked_seconds)
                          for g in groups],[("b",1,1,14400),("a",2,1,10800)])

    def test_employee_filter_name_code_workplace_combined_literal(self):
        self.employee("a","김민수","Ab%12","SS_GN1")
        self.employee("b","김민지","Ab_34","SS_GN2")
        self.employee("c","박","X","BT_GN1")
        self.employee("d","이","Y",None)
        for e in "abcd": self.record(e,e,DAY,DAY+3600)
        self.assertEqual(set(self.rows(Q(keyword="김민"))),{"a","b"})
        self.assertEqual(set(self.rows(Q(employee_code="ab%"))),{"a"})
        self.assertEqual(set(self.rows(Q(keyword="_"))),{"b"})
        self.assertEqual(set(self.rows(Q(employee_name="김",employee_code="AB",workplace_code="SS_GN2"))),{"b"})
        self.assertEqual(set(self.rows(Q(workplace_code=""))),{"d"})
        self.assertEqual(set(self.rows(Q(employee_id="c"))),{"c"})
        self.assertEqual(self.service.search(Q(keyword="' OR 1=1 --")).total,0)

    def test_open_threshold_exact_and_null_duration(self):
        self.employee("a");self.employee("b")
        self.record("exact","a",AS_OF-57600)
        self.record("long","b",AS_OF-57601)
        rows=self.rows()
        self.assertEqual(rows["exact"].status,S.OPEN)
        self.assertEqual(rows["long"].status,S.LONG_OPEN)
        self.assertIsNone(rows["long"].worked_seconds)
        self.assertEqual(rows["long"].worked_text,"—")
        p=self.service.search()
        self.assertEqual((p.statistics.open_count,p.statistics.long_open_count,p.statistics.review_required_count,
                          p.statistics.worked_seconds),(1,1,1,0))

    def test_override_existing_settings_no_mutation(self):
        self.employee("a")
        self.record("r","a",AS_OF-3601)
        self.write("UPDATE app_settings SET value_json='3600' WHERE setting_key='review_session_max_seconds'")
        self.assertEqual(self.rows()["r"].status,S.LONG_OPEN)
        self.assertEqual(self.query("SELECT status,revision,check_out_at FROM attendance_records"),[("OPEN",1,None)])
        self.write("UPDATE app_settings SET value_json='0' WHERE setting_key='review_session_max_seconds'")
        with self.assertRaises(AttendanceQueryUnavailable): self.service.search()

    def test_normal_review_void_long_completed_and_confirmed_separate(self):
        for i in "abcde": self.employee(i)
        self.record("ok","a",DAY,DAY+3600)
        self.record("review","b",DAY,DAY+3600,status="REVIEW",reason="private note")
        self.record("void","c",DAY,DAY+3600,status="VOID",reason="private note")
        self.record("long","d",DAY,DAY+57601)
        self.record("confirmed","e",DAY,DAY+57601,confirmed=True)
        p=self.service.search()
        rows={r.record_id:r for r in p.items}
        self.assertEqual([rows[k].status for k in ("ok","review","void","long","confirmed")],
                         [S.COMPLETED,S.REVIEW,S.VOID,S.REVIEW,S.COMPLETED])
        self.assertEqual(rows["long"].status_reason,"LONG_COMPLETED")
        self.assertEqual(rows["review"].stored_review_reason,"OTHER_REVIEW_REASON")
        self.assertEqual((p.statistics.completed_count,p.statistics.review_count,p.statistics.void_count,
                          p.statistics.worked_seconds,p.statistics.confirmed_worked_seconds),(2,2,1,61201,57601))
        self.assertEqual(self.service.search(Q(status=S.REVIEW)).total,2)
        self.assertEqual(self.service.search(Q(status="VOID")).statistics.worked_seconds,0)

    def test_bad_time_and_break_legacy_records_are_held(self):
        for e in "abcd": self.employee(e)
        self.record("bad-date","a",DAY,DAY+3600,work_date="2026-02-30")
        self.record("future","b",AS_OF+1)
        self.record("broken","c",DAY,DAY+3600)
        self.record("overlap","d",DAY,DAY+10800)
        # Simulate legacy/corrupt data; only this isolated fixture drops a guard.
        self.write("DROP TRIGGER break_validate_insert")
        self.add_break("extra","broken",3601)
        self.add_break("over1","overlap",1800,DAY+900)
        self.add_break("over2","overlap",1800,DAY+1200)
        rows=self.rows()
        self.assertEqual([rows[k].status_reason for k in ("bad-date","future","broken","overlap")],
                         ["INVALID_TIME","INVALID_TIME","INVALID_BREAK","INVALID_BREAK"])
        self.assertTrue(all(r.worked_seconds is None for r in rows.values()))
        self.assertEqual(self.service.search().statistics.worked_seconds,0)

    def test_retired_deleted_employee_history_and_current_workplace(self):
        self.employee("a","퇴직 직원")
        self.record("r","a",DAY,DAY+3600)
        self.write("""UPDATE employees SET status='RESIGNED',resigned_on='2026-12-26',
                   workplace_code='BT_GN2',deleted_at=?,deleted_by=?,revision=revision+1 WHERE employee_id='a'""",
                   (AS_OF,self.owner.admin_id))
        r=self.service.search(Q(employee_id="a")).items[0]
        self.assertTrue(r.employee_deleted)
        self.assertEqual((r.employee_status,r.workplace_name),("RESIGNED","벌툰 강남 2호점"))
        self.assertEqual(self.service.search(Q(workplace_code="SS_GN1")).total,0)

    def test_numeric_sort_null_last_and_stable_ties(self):
        for e in "abcd": self.employee(e)
        self.record("r1","a",DAY,DAY+9*3600)
        self.record("r2","b",DAY,DAY+10*3600)
        self.record("r3","c",DAY,DAY+9*3600)
        self.record("r4","d",AS_OF-1)
        self.assertEqual([r.record_id for r in self.service.search(Q(sort_by="worked_seconds",descending=False)).items],
                         ["r1","r3","r2","r4"])
        self.assertEqual([r.record_id for r in self.service.search(Q(sort_by="worked_seconds")).items],
                         ["r2","r1","r3","r4"])

    def test_branch_isolation_and_missing_employee(self):
        self.employee("a")
        self.record("ours","a",DAY,DAY+60)
        self.second_branch()
        self.assertEqual(set(self.rows()),{"ours"})
        for ident in ("foreign","unknown"):
            with self.assertRaises(AttendanceQueryNotFound): self.service.search(Q(employee_id=ident))
            with self.assertRaises(AttendanceQueryNotFound): self.service.statistics_by_employee(Q(employee_id=ident))

    def test_query_validation(self):
        for q in (Q(limit=0),Q(limit=True),Q(limit=501),Q(offset=-1),Q(descending="false"),
                  Q(start_date="2026-02-30"),Q(start_date="20261225"),Q(start_date="2027-01-01",end_date="2026-12-31"),
                  Q(sort_by="record_id;DROP TABLE employees"),Q(status="ACTIVE"),Q(workplace_code="BR"),
                  Q(employee_id=" "),Q(keyword="bad\ninput"),Q(employee_name=123),{}):
            with self.subTest(q=q),self.assertRaises(AttendanceQueryValidationError): self.service.search(q)

    def test_success_query_is_read_only_and_repositories_require_transaction(self):
        self.employee("a")
        self.record("r","a",DAY,DAY+3600)
        self.event("event")
        tables=["attendance_records","attendance_events","break_records","audit_logs","employees","app_settings"]
        snapshot=lambda:{table:self.query(f"SELECT * FROM {table} ORDER BY rowid") for table in tables}
        before=snapshot()
        self.service.search();self.service.statistics_by_employee();self.service.events();self.service.event_detail("event")
        self.assertEqual(snapshot(),before)
        self.assertEqual(self.query("PRAGMA user_version"),[(8,)])
        self.integrity()
        for read_only in (True,False):
            with closing(get_connection(self.db,read_only=read_only)) as conn:
                for cls in (AttendanceQueryRepository,AttendanceEventQueryRepository):
                    with self.assertRaises(RuntimeError): cls(conn)
                conn.execute("BEGIN")
                if not read_only:
                    with self.assertRaises(RuntimeError): AttendanceQueryRepository(conn)


class EventTests(QueryFixture):
    def test_unknown_employee_left_join_and_exception_filter(self):
        self.event("unregistered")
        self.event("inactive",outcome="INACTIVE",reason="CARD_LOST",tagged=DAY+1)
        self.event("invalid",uid=None,raw="sensitive input",outcome="INVALID",reason="INVALID_UID_FORMAT",tagged=DAY+2)
        items=self.service.events().items
        self.assertEqual(len(items),3)
        self.assertTrue(all(r.employee_id is None for r in items))
        self.assertEqual(self.service.events(E(outcome="INACTIVE",reason="CARD_LOST")).total,1)
        self.assertEqual(self.service.events(E(workplace_code="")).total,0)
        self.assertEqual(self.service.events(E(keyword="any")).total,0)
        self.assertEqual(items[0].uid_masked,"****")
        self.assertNotIn("sensitive input",repr(asdict(items[0])))

    def test_tag_dates_inclusive_and_no_timezone_shift(self):
        for ident,stamp in (("prior",DAY-1),("first",DAY),("last",DAY+86399),("next",DAY+86400)):
            self.event(ident,tagged=stamp)
        p=self.service.events(E(start_date="2026-12-25",end_date="2026-12-25"))
        self.assertEqual([r.event_id for r in p.items],["last","first"])
        self.assertEqual(p.items[0].tagged_text,"2026-12-25 23:59:59")
        self.assertEqual(self.service.events(E(end_date="2026-12-25")).total,3)

    def test_success_events_opt_in_and_card_reassignment_uses_original_assignment(self):
        # Real service processes tags (not synthetic write of attendance outcomes).
        self.employee("a");self.employee("b")
        self.assign("a",self.owner.admin_id)
        first=self.tag(DAY+10,110,"CHECK_IN")
        self.assertEqual(first.outcome,"CHECK_IN")
        self.assertEqual(self.tag(DAY+3600,3700,"CHECK_OUT").outcome,"CHECK_OUT")
        self.write("""UPDATE card_assignments SET returned_at=?,returned_by=?,return_reason='회수'
                   WHERE assignment_id='as'""",(DAY+3700,self.owner.admin_id))
        self.write("""INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,assigned_at,assigned_by)
                   VALUES('as2','b','c','b',?,?)""",(DAY+3800,self.owner.admin_id))
        next_tag=self.tag(DAY+3900,4000,"CHECK_IN")
        self.assertEqual(next_tag.outcome,"CHECK_IN")
        self.assertEqual(self.service.events().total,0)
        history=self.service.events(E(include_success=True,employee_id="a"))
        self.assertEqual(history.total,2)
        self.assertTrue(all(r.employee_id=="a" and r.assignment_id=="as" for r in history.items))
        self.assertEqual(self.service.events(E(include_success=True,employee_id="b")).total,1)
        detail=self.service.event_detail(first.event_id)
        self.assertEqual(detail.linked_record_ids,(first.record_id,))
        self.assertEqual(detail.event.record_id,first.record_id)
        self.assertEqual(self.service.search(Q(employee_id="a")).statistics.worked_seconds,3590)
        self.integrity()

    def test_real_duplicate_unregistered_inactive_and_review_events(self):
        self.employee("a")
        self.assertEqual(self.tag(DAY,100,"CHECK_IN").outcome,"UNREGISTERED")
        self.assign("a",self.owner.admin_id)
        self.assertEqual(self.tag(DAY+10,110,"CHECK_IN").outcome,"CHECK_IN")
        self.assertEqual(self.tag(DAY+11,111,"CHECK_IN").outcome,"DUPLICATE")
        self.assertEqual(self.tag(DAY+20,120,"CHECK_IN").outcome,"REVIEW")
        self.assertEqual(self.tag(DAY+3600,3700,"CHECK_OUT").outcome,"CHECK_OUT")
        # Missing current assignment after checkout; the old attendance remains.
        self.write("""UPDATE card_assignments SET returned_at=?,returned_by=?,return_reason='회수'
                   WHERE assignment_id='as'""",(DAY+3610,self.owner.admin_id))
        self.assertEqual(self.tag(DAY+3620,3720,"CHECK_IN").outcome,"INACTIVE")
        p=self.service.events()
        self.assertEqual({(e.outcome,e.reason) for e in p.items},
             {("UNREGISTERED","CARD_NOT_FOUND"),("DUPLICATE","RECENT_TRANSITION"),
              ("REVIEW","ALREADY_CHECKED_IN"),("INACTIVE","CARD_UNASSIGNED")})
        self.assertEqual(self.service.events(E(employee_id="a")).total,2)
        self.assertEqual(self.service.search().total,1)

    def test_review_link_explicit_only_and_clock_suspect(self):
        self.employee("a")
        self.assign("a",self.owner.admin_id)
        self.event("in",assignment="as",outcome="CHECK_IN",reason=None,quality="SUSPECT")
        self.record("r","a",DAY,DAY+3600,check_in_event="in")
        self.event("err",assignment="as",outcome="REVIEW",reason="SESSION_REQUIRES_REVIEW",tagged=DAY+1)
        self.event("linked",assignment="as",outcome="REVIEW",reason="CLOCK_DRIFT",tagged=DAY+2,quality="SUSPECT")
        self.write("""INSERT INTO attendance_event_reviews(review_id,event_id,record_id,admin_id,resolution,reason)
                   VALUES('note','linked','r',?,'LINKED','private note')""",(self.owner.admin_id,))
        self.assertEqual(self.service.event_detail("err").linked_record_ids,())
        self.assertEqual(self.service.event_detail("linked").linked_record_ids,("r",))
        self.assertIsNone(self.service.event_detail("linked").event.record_id)
        self.assertEqual(self.service.events(E(has_review=True,clock_quality="SUSPECT")).total,1)
        r=self.rows()["r"]
        self.assertEqual((r.status,r.status_reason,r.review_history_count),(S.REVIEW,"CLOCK_SUSPECT",1))

    def test_uid_masking_super_and_general(self):
        self.event("normal",uid="0009876543")
        self.event("short",uid="ABC")
        self.event("invalid",uid=None,raw="unparsed private data",reason="arbitrary private note",outcome="INVALID")
        self.assertEqual(self.service.event_detail("normal").event.uid_masked,"****6543")
        self.assertIsNone(self.service.event_detail("normal").raw_uid)
        self.assertEqual(self.service.event_detail("short").event.uid_masked,"****")
        detail=self.service.event_detail("normal",reveal_uid=True)
        self.assertEqual((detail.raw_uid,detail.normalized_uid,detail.uid_revealed),("0009876543","0009876543",True))
        self.assertNotIn("0009876543",repr(detail))
        self.assertEqual(self.service.event_detail("invalid").event.reason,"OTHER_REVIEW_REASON")
        member,access,service=self.manager()
        self.assertEqual(service.events().total,3)
        self.assertIsNone(service.event_detail("normal").normalized_uid)
        with self.assertRaises(AttendanceQueryPermissionDenied): service.event_detail("normal",reveal_uid=True)
        self.assertEqual(service.events().total,3)  # denial does not end session
        self.access.set_admin_active(member.admin_id,is_active=False)
        with self.assertRaises(SessionRequired): service.events()

    def test_branch_and_input_validation(self):
        self.second_branch()
        self.event("ours")
        self.assertEqual([row.event_id for row in self.service.events().items],["ours"])
        with self.assertRaises(AttendanceQueryNotFound): self.service.event_detail("foreign-event",reveal_uid=True)
        with self.assertRaises(AttendanceQueryNotFound): self.service.events(E(employee_id="foreign"))
        for e in (E(outcome="CHECK_IN"),E(clock_quality="GPS"),E(reason="private"),E(has_review=1),E(input_source="BAD"),
                  E(sort_by="raw_uid"),E(include_success="yes"),E(device_id=""),E(end_date="2026-02-30")):
            with self.subTest(e=e),self.assertRaises(AttendanceQueryValidationError): self.service.events(e)
        with self.assertRaises(AttendanceQueryValidationError): self.service.event_detail(None)
        with self.assertRaises(AttendanceQueryValidationError): self.service.event_detail("ours",reveal_uid=1)

    def test_event_paging_reason_and_quality(self):
        self.event("a",tagged=DAY,reason="INVALID_UID_FORMAT;CLOCK_DRIFT",outcome="INVALID",quality="SUSPECT")
        self.event("b",tagged=DAY,reason="UID_FRAME_TIMEOUT",outcome="INVALID")
        self.event("c",tagged=DAY,reason="CARD_NOT_FOUND")
        p=self.service.events(E(limit=1,offset=1))
        self.assertEqual((p.total,p.items[0].event_id),(3,"b"))
        self.assertEqual(self.service.events(E(reason="CLOCK_DRIFT")).items[0].event_id,"a")
        self.assertEqual(self.service.events(E(reason="UID_FRAME_TIMEOUT")).items[0].reason,"UID_FRAME_TIMEOUT")


class AccessTests(QueryFixture):
    def test_session_expiration_logout_and_direct_constructor(self):
        with self.assertRaises(SessionRequired): AttendanceQueryService(None)
        self.elapsed=111
        with self.assertRaises(SessionRequired): self.service.search()
        auth=self.auth()
        session=auth.login("owner",PASSWORD)
        service=AttendanceQueryService(AdminSessionAccess(auth,session))
        auth.logout()
        with self.assertRaises(SessionRequired): service.events()

    def test_snapshot_keeps_summary_and_rows_consistent_during_concurrent_write(self):
        self.employee("a")
        self.record("r","a",DAY,DAY+3600)
        original=AttendanceQueryRepository.page
        # Writer can commit in WAL while snapshot is open. Query should not see the new row.
        def page(repo,*args):
            self.record("new","a",DAY+7200,DAY+10800)
            return original(repo,*args)
        with patch.object(AttendanceQueryRepository,"page",page):
            first=self.service.search()
        self.assertEqual((first.total,len(first.items)),(1,1))
        self.assertEqual(self.service.search().total,2)

    def test_missing_view_fails_without_raw_db_details(self):
        self.write("DROP VIEW v_attendance_summary")
        with self.assertRaises((AttendanceQueryUnavailable,AuthError)) as ctx: self.service.search()
        self.assertNotIn("v_attendance_summary",str(ctx.exception))


class V7Tests(Fixture):
    VERSION=7

    def test_v7_refuses_without_schema_changes(self):
        _owner,access=self.setup_admin()
        with self.assertRaises(AttendanceQueryUnavailable): AttendanceQueryService(access).search()
        self.assertEqual(self.query("PRAGMA user_version"),[(7,)])
