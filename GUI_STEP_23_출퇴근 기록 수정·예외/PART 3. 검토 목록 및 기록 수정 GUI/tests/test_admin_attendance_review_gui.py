"""STEP 23 PART 3. Run from project root, real SQLite with disposable fixtures."""
from datetime import date
import tkinter as tk
import unittest
from unittest.mock import Mock, patch
from app.gui.components.attendance_correction import (
    AttendanceCorrectionDialog, draft, stamp, parse, KEEP, UNKNOWN, NONE, SPANS, VOID, EDIT, MISSING)
from app.gui.pages.attendance_review import AttendanceReviewPage, values
from app.gui.navigation import PAGES
from app.gui.theme import Theme
from app.models.auth import AuthError
from app.services.attendance_correction_service import CorrectionError,CorrectionConflict
from app.services.attendance_review_service import AttendanceReviewService
from test_admin_attendance_query import QueryFixture,ts
from test_admin_overall_schedule_calendar import Fixture

D,E="2027-01-04","2027-01-05"
T=ts(D+" 09:00")
U=T+86400+120


class FormTests(unittest.TestCase):
    def test_invalid_date_and_time(self):
        for value in ("2027-02-29 09:00", "09:00", D+" 25:00",D+" 09:60",D+" 09:00Z"):
            with self.assertRaises(CorrectionError):
                parse(value)

    def test_night_and_seconds(self):
        data,text=draft(D+" 22:00:03",E+" 06:00:03",SPANS,
            D+" 23:50 ~ "+E+" 00:10\n"+E+" 03:20 ~ "+E+" 03:30",None)
        self.assertEqual(stamp(data["start"]),D+" 22:00:03")
        self.assertIn("7:30:00",text)

    def test_break_errors(self):
        for rest in ("","invalid", D+" 08:00 ~ "+D+" 10:00",
                     (D+" 12:00 ~ "+D+" 13:00\n")*2):
            with self.assertRaises(CorrectionError):
                draft(stamp(T),stamp(T+30000),SPANS,rest,None)

    def test_no_break_vs_unknown(self):
        for mode,text in [(UNKNOWN,"미확정"),(NONE,"1:00:00")]:
            data,summary=draft(stamp(T),stamp(T+3600),mode,"",None)
            self.assertIn(text,summary)
            self.assertEqual(bool(data.get("no_break")),mode==NONE)

    def test_reversed_or_missing(self):
        for end in ("",stamp(T),stamp(T-10)):
            with self.assertRaises(CorrectionError):
                draft(stamp(T),end,NONE,"",None)


class ReviewFixture(QueryFixture):
    VERSION=11
    shift=Fixture.shift

    def setUp(self):
        super().setUp()
        self.employee("a","김민수","001")
        self.assign("a",self.owner.admin_id)
        self.queue=AttendanceReviewService(self.access,now=lambda:U)

    def rows_for_review(self):
        return self.queue.search(D,E)[1]

    def fake(self,item,mode=EDIT):
        w=object.__new__(AttendanceCorrectionDialog)
        w.page=Mock()
        w.page.run=lambda f:f()
        w.page.service=self.queue
        w.winfo_exists=lambda:True
        w.close=Mock()
        w.people=(item.person,)
        w.item=item
        w.evidence=item.key.startswith("e:")
        w.old=self.queue.original(item)[0] if item.key.startswith("r:") else None
        for k,v in dict(reason="근무자 확인",action=mode,start=stamp(T),end=stamp(T+3600),mode=NONE).items():
            setattr(w,k,Mock())
            getattr(w,k).get.return_value=v
        w.person=Mock()
        w.person.current.return_value=0
        w.spans,w.error,w.preview=Mock(),Mock(),Mock()
        return w


@patch("app.gui.components.attendance_correction.messagebox.askyesno",return_value=True)
class QueueTests(ReviewFixture):
    def test_next_day_then_manual_checkout(self,ask):
        self.shift("p","a",D,"09:00","18:00")
        self.shift("n","a",E,"09:00","18:00")
        self.tag(T,1,"CHECK_IN")
        self.tag(U,2,"CHECK_IN")
        before=self.query("SELECT * FROM attendance_events ORDER BY tagged_at")
        current,previous=self.rows_for_review()
        self.assertIn("퇴근 누락",previous.tags)
        self.assertIn("근무 중",current.tags)
        self.assertEqual(self.queue.original(previous)[1:],(T,None))
        w=self.fake(previous)
        w.end.get.return_value=stamp(T+32400)
        w.save()
        w.page.refresh.assert_called_once()
        self.assertEqual(self.queue.edits.get(w.old.record_id).worked_seconds,32400)
        self.assertEqual(self.queue.edits.get(current.key[2:]).status,"OPEN")
        self.assertEqual(before,self.query("SELECT * FROM attendance_events ORDER BY tagged_at"))
        self.assertTrue(self.queue.edits.history(w.old.record_id))
        self.assertFalse(any("퇴근 누락" in x.tags for x in self.rows_for_review()))
        self.integrity()

    def test_checkout_only(self,ask):
        self.tag(T+3600,1,"CHECK_OUT")
        item,=self.rows_for_review()
        self.assertTrue(item.key.startswith("e:"))
        w=self.fake(item,"퇴근 태그로 출근 보완")
        w.save()
        row,=self.rows_for_review()
        self.assertEqual(self.queue.original(row)[1:],(None,T+3600))
        self.assertEqual(self.query("SELECT resolution FROM attendance_event_reviews"),[("LINKED",)])
        self.assertEqual(self.query("SELECT count(*) FROM attendance_events"),[(1,)])

    def test_schedule_only(self,ask):
        self.shift("p","a",D,"09:00","10:00")
        item,=self.rows_for_review()
        self.assertIn("출근 누락",item.tags)
        self.assertIn("09:00:00~10:00:00",values(item))
        w=self.fake(item,"근무 기록 수동 등록")
        w.save()
        item,=self.rows_for_review()
        self.assertTrue(item.key.startswith("r:"))
        self.assertEqual(self.query("SELECT * FROM attendance_events"),[])

    def test_refusal_and_required_reason(self,ask):
        self.record("x","a",T)
        w=self.fake(self.rows_for_review()[0])
        w.reason.get.return_value=" "
        w.save()
        ask.assert_not_called()
        w.reason.get.return_value="입력 오류"
        ask.return_value=False
        w.save()
        self.assertIsNone(self.queue.edits.get("x").check_out_at)

    def test_void(self,ask):
        self.record("x","a",T,T+500)
        self.fake(self.rows_for_review()[0],VOID).save()
        item,=self.rows_for_review()
        self.assertEqual(item.tags,("무효",))

    def test_mark_missing(self,ask):
        self.record("x","a",T)
        row,=self.rows_for_review()
        self.assertIn("장시간",row.tags)
        self.fake(row,MISSING).save()
        self.assertEqual(self.queue.edits.get("x").missing_checkout,1)

    def test_original_unchanged_concurrent_update(self,ask):
        self.tag(T,1,"CHECK_IN")
        row,=self.rows_for_review()
        w=self.fake(row)
        edited=self.queue.edits.correct(w.old,start=T+120,end=T+600,reason="다른 관리자 확인")
        w.save()
        w.error.configure.assert_called()
        with self.assertRaises(CorrectionConflict):
            self.queue.original(row)
        new,=self.rows_for_review()
        self.assertEqual(self.queue.original(new),(edited,T,None))

    def test_expired_session(self,ask):
        self.record("x","a",T)
        w=self.fake(self.rows_for_review()[0])
        self.elapsed+=15
        w.save()
        w.close.assert_called()
        self.assertEqual(self.query("SELECT status FROM attendance_records"),[("OPEN",)])
        with self.assertRaises(AuthError):
            self.rows_for_review()

    def test_branch_filter_and_dates(self,ask):
        self.second_branch()
        self.record("x","a",T,T+100)
        item,=self.rows_for_review()
        self.assertTrue(item.matches("민수","SS_GN1","미확정"))
        self.assertTrue(item.matches("001",None,"전체"))
        self.assertFalse(item.matches("001","SS_GN2","전체"))
        self.assertFalse(item.matches("002",None,"전체"))
        for a,b in [(D,""),(E,D),("2024-01-01",D)]:
            with self.assertRaises(CorrectionError):
                self.queue.search(a,b)

    def test_preserve_and_delete_breaks(self,ask):
        r=self.queue.edits.create("a",T,T+3600,reason="수동",breaks=[(T+60,T+180)])
        keep,_=draft(stamp(T),stamp(T+4000),KEEP,"",r)
        r=self.queue.edits.correct(r,reason="시간 정정",**keep)
        self.assertEqual(len(r.breaks),1)
        self.fake(self.rows_for_review()[0]).save()
        self.assertEqual(self.queue.edits.get(r.record_id).breaks,())

    def test_protected(self,ask):
        self.record("x","a",T,T+3600,confirmed=True)
        self.assertIn("확정·보호",self.rows_for_review()[0].tags)


class RealGuiTests(ReviewFixture):
    def setUp(self):
        super().setUp()
        try:
            root=tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical display")
        self.root=root
        self.addCleanup(root.destroy)
        self.errors=[]
        root.report_callback_exception=lambda *e:self.errors.append(e)
        root.geometry("1200x780")
        self.record("x","a",T)
        spec=next(s for s in PAGES if s.key=="attendance_review")
        self.page=AttendanceReviewPage(root,Theme(root),spec,None,service=self.queue,
            run=lambda f:f(),today=lambda:date.fromisoformat(E))
        self.page.pack(fill="both",expand=True)
        self.page.on_show()
        root.update()
        self.page.table.tree.selection_set("r:x")
        self.page.open_selected()
        root.update()

    def test_save_and_filter(self):
        d=self.page.dialog
        d.end.set(stamp(T+300))
        d.reason.insert(0,"누락 태그 확인")
        self.page.keyword.set("001")
        with patch("app.gui.components.attendance_correction.messagebox.askyesno",return_value=True):
            d.save()
        self.root.update()
        self.assertEqual(self.page.keyword.get(),"001")
        self.assertEqual(self.queue.edits.get("x").check_out_at,T+300)
        self.assertFalse(self.errors)

    def test_hide_and_restore(self):
        self.page.keyword.set("김")
        self.page.on_hide()
        self.assertIsNone(self.page.dialog)
        self.page.on_show()
        self.assertEqual(self.page.keyword.get(),"김")
        self.assertFalse(self.errors)


class ReviewBoundaryTests(ReviewFixture):
    def test_over_500_and_pagination(self):
        from contextlib import closing
        from app.database.connection import get_connection
        with closing(get_connection(self.db)) as c:
            with c:
                c.executemany("""INSERT INTO attendance_records
                    (record_id,branch_id,employee_id,work_date,check_in_at,check_out_at,status)
                    VALUES(?,'b','a',?,?,?,'COMPLETED')""",
                    [(str(i),D,T+i*60,T+i*60+30) for i in range(501)])
        rows=self.rows_for_review()
        self.assertEqual(len(rows),501)
        page=object.__new__(AttendanceReviewPage)
        page.rows={x.key:x for x in rows}
        page.table,page.prev,page.next_button,page.number=Mock(),Mock(),Mock(),Mock()
        seen=[]
        for n in range(3):
            page.page_index=n
            page.render()
            seen.extend(x[0] for x in page.table.set_rows.call_args.args[0])
        self.assertEqual(seen,list(page.rows))

    def test_protect_same_day_active_session(self):
        self.shift("p","a",E,"09:00","18:00")
        self.record("x","a",U-120)
        row,=self.rows_for_review()
        self.assertNotIn("퇴근 누락",row.tags)
        self.assertNotIn("검토 필요",row.tags)

    def test_night_schedule_not_missing_before_end(self):
        self.shift("p","a",D,"22:00","06:00")
        self.record("x","a",ts(D+" 22:00"))
        at=ts(E+" 02:00")
        row,=AttendanceReviewService(self.access,now=lambda:at).search(D,E)[1]
        self.assertNotIn("퇴근 누락",row.tags)
        row,=self.rows_for_review()
        self.assertIn("퇴근 누락",row.tags)

    def test_ambiguous_event_not_misidentified_as_checkout(self):
        self.record("x","a",T)
        self.tag(U,1,"AUTO")
        row,=[r for r in self.rows_for_review() if "태그 검토" in r.tags]
        self.assertTrue(row.key.startswith("t:"))
        self.assertNotIn("0001234567",repr(row))
        self.assertEqual(row.detail,"SHIFT_DIRECTION_UNCLEAR")

    def test_void_does_not_hide_missing_checkin(self):
        self.shift("p","a",D,"09:00","18:00")
        self.record("x","a",T,T+60)
        self.queue.edits.void(self.queue.edits.get("x"),reason="오등록")
        rows=self.rows_for_review()
        self.assertEqual(len(rows),2)
        self.assertEqual(sum("출근 누락" in r.tags for r in rows),1)

    def test_no_future_schedule(self):
        self.shift("later","a",E,"11:00","19:00")
        self.assertFalse(self.rows_for_review())

    def test_manual_break_on_overnight(self):
        a,b=ts(D+" 22:00"),ts(E+" 06:00")
        self.record("x","a",a,b)
        data,summary=draft(stamp(a),stamp(b),SPANS,D+" 23:45 ~ "+E+" 00:15",None)
        self.queue.edits.correct(self.queue.edits.get("x"),reason="휴게 확인",**data)
        item,=self.rows_for_review()
        self.assertEqual(item.rest,1800)
        self.assertEqual(values(item)[-2],"01-05 06:00:00")
        self.assertIn("7:30:00",summary)
