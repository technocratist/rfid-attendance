from dataclasses import replace
from datetime import date
from unittest.mock import patch
from contextlib import closing
import sqlite3
from test_admin_attendance_query import QueryFixture
from app.database.payroll_policy_migration import migrate,check_migration,MigrationError
from app.database.connection import get_connection
from app.database.schema_versions import supports_attendance_schema
from app.services.minimum_wage_service import MinimumWageService,WageInput,CorrectionError
from app.services.admin_audit_query import AdminAuditQueryService,AuditQuery
from app.services.attendance_alert import inspect_branch
from app.services.attendance_bulk import AttendanceBulkConfirmationService
from scripts.windows_autostart import check_config

DATA=WageInput("2028-01-01","2028-12-31",12000,"시험 고시","https://example.org/test","2027-01-01")


class Upgrade(QueryFixture):
    VERSION=11

    def test_upgrade(self):
        self.employee("a")
        self.event("a")
        tables=("minimum_wages","employees","attendance_events","admin_users","app_settings","audit_logs")
        saved={t:self.query("select * from "+t) for t in tables}
        self.assertEqual(check_migration(self.db)[0],11)
        result=migrate(self.db)
        self.assertEqual(check_migration(result.backup)[0],11)
        self.assertEqual(check_migration(self.db)[0],12)
        self.assertFalse(migrate(self.db).migrated)
        for t in tables:
            self.assertEqual(saved[t],[x[:len(saved[t][0])] for x in self.query("select * from "+t)])
        self.assertEqual(self.query("select count(*) from minimum_wage_versions"),[(len(saved["minimum_wages"]),)])
        check_config(self.db,"BR","DEV")
        self.service.search()
        self.integrity()

    def test_cli_and_legacy_source(self):
        from scripts.migrate_payroll_policy import main
        for flag in ("--check","--apply","--check","--apply"):
            self.assertEqual(main(["--db",str(self.db),flag]),0)
        self.assertEqual(len(list(self.folder.glob("*.pre_v12_*.db"))),1)
        api=MinimumWageService(self.access,today=lambda:date(2027,1,2))
        old=api.at("2027-01-01")
        self.assertIsNone(old.verified_on)
        new=api.save(replace(DATA,first=old.effective_from,last="2027-12-31",
                             amount=old.hourly_wage_krw),"출처 확인",old)
        self.assertEqual(new.revision,2)
        self.assertIn(old,api.list(history=True)[0])

    def test_rollback(self):
        with patch("app.database.payroll_policy_migration.DDL",["CREATE TABLE interrupted(a)","BAD SQL"]):
            with self.assertRaises(sqlite3.Error):
                migrate(self.db)
        self.assertFalse(self.query("select name from sqlite_schema where name='interrupted'"))
        self.assertEqual(check_migration(self.db)[0],11)
        self.assertEqual(len(list(self.folder.glob("*.pre_v12_*.db"))),1)

    def test_partial(self):
        self.write("ALTER TABLE minimum_wages ADD COLUMN note TEXT")
        with self.assertRaises(MigrationError):
            check_migration(self.db)


class Wages(QueryFixture):
    VERSION=12

    def setUp(self):
        super().setUp()
        self.api=MinimumWageService(self.access,today=lambda:date(2027,1,2))

    def test_save_history(self):
        self.assertIsNone(self.api.at("2027-01-02"))
        old=self.api.save(DATA,"신규")
        new=self.api.save(replace(DATA,first="2028-07-01",amount=13000),"변경",old)
        self.assertEqual(self.api.at("2028-06-30").hourly_wage_krw,12000)
        self.assertEqual(self.api.at("2028-07-01"),new)
        self.assertEqual(self.api.at("2028-12-31"),new)
        self.assertIsNone(self.api.at("2029-01-01"))
        self.assertEqual(len(self.api.list(history=True)[0]),3)
        self.assertEqual(self.api.list("2028-02-29","2028-02-29")[0][0].revision,2)
        logs=AdminAuditQueryService(self.access).load(AuditQuery(category="minimum_wages"))
        self.assertEqual(len(logs.rows),3)
        self.assertIn("13000"," ".join(x.detail for x in logs.rows))
        with self.assertRaises(CorrectionError):
            self.api.save(replace(DATA,amount=50),"stale",old)

    def test_validation(self):
        for kw in [dict(first="2027-02-29"),dict(last="2027-12-31"),dict(title=" "),dict(url="file:///a"),
                   dict(amount=True),dict(amount=-1),dict(amount=0),dict(verified="2027-01-03")]:
            with self.assertRaises(CorrectionError):
                self.api.save(replace(DATA,**kw),"invalid")
        with self.assertRaises(CorrectionError):
            self.api.save(DATA," ")
        self.api.save(DATA,"초기")
        with self.assertRaises(CorrectionError):
            self.api.save(replace(DATA,first="2028-12-31",last=""),"중복")
        w=self.api.save(replace(DATA,first="2029-01-01",last=""),"무기한")
        self.assertEqual(self.api.at("2050-01-01"),w)

    def test_permissions(self):
        _,access,_=self.manager()
        api=MinimumWageService(access)
        self.assertFalse(api.list()[2])
        with self.assertRaises(CorrectionError):
            api.save(DATA,"권한")

    def test_atomicity(self):
        w=self.api.save(DATA,"최초")
        self.write("""CREATE TRIGGER deny BEFORE INSERT ON audit_logs WHEN NEW.action='CREATE'
              BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(CorrectionError):
            self.api.save(replace(DATA,first="2028-06-01"),"분할",w)
        self.assertEqual(self.api.list(history=True)[0],(w,))

    def test_lock(self):
        w=self.api.save(DATA,"최초")
        self.employee("a")
        self.write("""INSERT INTO payroll(payroll_id,branch_id,employee_id,period_start,period_end,status,
            calc_rule_version,input_snapshot_json,gross_amount_krw,deduction_amount_krw,net_amount_krw)
            VALUES('p','b','a','2028-01-01','2028-02-01','DRAFT','1','{}',0,0,0)""")
        self.write("UPDATE payroll SET status='FINAL',finalized_at=unixepoch(),finalized_by=?",(self.owner.admin_id,))
        with self.assertRaises(CorrectionError):
            self.api.save(replace(DATA,amount=5),"마감",w)
        self.api.save(replace(DATA,amount=12500,first="2028-02-01"),"마감 이후",w)
        self.assertEqual(self.api.at("2028-01-31").hourly_wage_krw,12000)

    def test_compatibility(self):
        self.employee("a")
        self.assign("a",self.owner.admin_id)
        self.tag(1798500000,100,"CHECK_IN")
        self.tag(1798503600,3700,"CHECK_OUT")
        self.assertEqual(len(self.service.search().items),1)
        self.assertTrue(AttendanceBulkConfirmationService(self.access,now=lambda:1798600000).preview(
            "2026-12-28","2026-12-28").rows)
        inspect_branch(self.db,"BR",1798503700)
        self.integrity()

    def test_incomplete(self):
        self.write("DROP TRIGGER tr_wage_keep")
        with closing(get_connection(self.db,read_only=True)) as c:
            self.assertFalse(supports_attendance_schema(c))

    def test_backup_restore(self):
        from app.services.backup_service import create_snapshot,restore_snapshot,verify_snapshot
        self.api.save(DATA,"등록")
        folder=create_snapshot(self.db,self.folder/"backups").snapshot.folder
        self.assertEqual(verify_snapshot(folder).schema_version,12)
        restored=self.folder/"restored.db"
        restore_snapshot(folder,restored)
        self.assertEqual(check_migration(restored),(12,1))
        self.assertEqual(self.query("select * from minimum_wage_versions"),
                         self.query("select * from minimum_wage_versions",db=restored))

    def test_display(self):
        from app.gui.pages.payroll_policy import display,last_day
        w=self.api.save(DATA,"등록")
        self.assertEqual(last_day(w.effective_to),DATA.last)
        self.assertEqual(display(w,DATA.last,False)[0],"적용 중")
        self.assertEqual(display(w,"2029-01-01",False)[0],"종료")
        self.assertEqual(display(w,"2026-01-01",False)[0],"예정")

    def test_window(self):
        import tkinter as tk
        from app.gui.pages.payroll_policy import MinimumWagePage
        from app.gui.theme import Theme
        from app.gui.navigation import PAGES
        try:
            root=tk.Tk()
        except tk.TclError:
            self.skipTest("Display required")
        self.addCleanup(root.destroy)
        page=MinimumWagePage(root,Theme(root),next(x for x in PAGES if x.key=="payroll_policy"),
                             None,service=self.api,run=lambda f:f())
        page.pack(fill="both",expand=True)
        page.on_show()
        page.edit()
        w=page.dialog
        for key,value in (("first",DATA.first),("last",DATA.last),("amount","12000"),
                          ("title_var",DATA.title),("verified",DATA.verified),("url",DATA.url)):
            getattr(w,key).set(value)
        w.reason.insert(0,"등록")
        with patch("tkinter.messagebox.askyesno",return_value=True):
            w.save()
        self.assertEqual(len(page.rows),1)
        page.history.set(True)
        page.refresh()
        self.assertTrue(page.buttons[0].instate(["disabled"]))


import test_admin_schedule_integration as schedule
import test_embedded_alert_worker as embedded


class V12Schedule(schedule.WorkflowTests):
    VERSION=12


class V12Worker(embedded.EmbeddedTests):
    VERSION=12

    def start(self):
        self.host.start(self.db,"BR","HID",12,False,self.logger)

    def test_checks(self):
        import attendance_gui_entry,cli_entry
        for entry in (cli_entry,attendance_gui_entry):
            self.assertEqual(entry.main(["--config",str(self.path),"--check"]),0)
