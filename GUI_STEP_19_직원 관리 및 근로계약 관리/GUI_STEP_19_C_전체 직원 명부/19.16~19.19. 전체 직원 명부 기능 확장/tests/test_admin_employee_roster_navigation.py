"""STEP 19.16–19.19: search, global ordering, detail routes & scoped audit."""
from dataclasses import replace
from datetime import date
from unittest.mock import Mock, patch
import unittest

from app.models.auth import AdminPermissionDenied, SessionRequired
from app.models.employee import EmployeeValidationError, WORKPLACES
from app.services.admin_audit_query import AdminAuditQueryService, AuditQuery, AuditQueryUnavailable
from app.services.admin_session_access import AdminSessionAccess
from app.services.employee_service import EmployeeService
from app.services.employment_term_service import EmploymentTermService
from app.services.contract_schedule_policy import parse_fixed_schedule
from app.gui.employee_roster import COLUMNS
from app.gui.pages.employees import EmployeesPage
from test_admin_employee_roster import RosterFixture, DETAILED, VARIABLE
from test_admin_login import PASSWORD, NEW_PASSWORD, tk


def codes(page):
    return [i.employee.employee_code for i in page.items]


class SearchFilterSortTests(RosterFixture):
    def test_target_partial_match_and_phone_normalization(self):
        self.employee("0001", name="Alice 김", phone="01012345678")
        self.employee("Alice", name="Bob", phone="07012340001")
        self.employee("0003", name="Literal_%", phone=None)
        self.assertEqual(codes(self.terms.roster(keyword="ali",search_target="name")), ["0001"])
        self.assertEqual(codes(self.terms.roster(keyword="ALICE",search_target="code")), ["Alice"])
        self.assertEqual(codes(self.terms.roster(keyword="1234-5678",search_target="phone")), ["0001"])
        self.assertEqual(codes(self.terms.roster(keyword="0701234",search_target="phone")), ["Alice"])
        self.assertEqual(codes(self.terms.roster(keyword="0001",search_target="code")), ["0001"])
        self.assertEqual(codes(self.terms.roster(keyword="_%",search_target="name")), ["0003"])
        self.assertEqual(self.terms.roster(keyword="---",search_target="phone").total, 0)
        self.assertEqual(self.terms.roster(keyword="",search_target="phone").total, 3)
        self.assertEqual(self.terms.roster(keyword="Alice").total, 2)

    def test_combined_filters_and_legacy_values(self):
        a=self.employee("001",name="김A",workplace_code="SS_GN1",position="계약직")
        b=self.employee("002",name="김B",workplace_code="SS_GN1",position="계약직")
        self.employees.update(b.employee_id,replace(b.as_input(),status="INACTIVE"),expected_revision=b.revision)
        self.employee("003",name="김C",workplace_code="BT_GN1",position="계약직")
        self.employee("004",name="김D",workplace_code="SS_GN1",position="정규직")
        self.employee("005",name="박E",workplace_code="SS_GN1",position="계약직")
        self.write("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on,status,position) VALUES('legacy','b','006','Legacy','2020-01-01','ACTIVE','매니저')")
        self.write("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on,status) VALUES('empty','b','007','Empty','2020-01-01','ACTIVE')")
        filters=dict(keyword="김",search_target="name",workplace="SS_GN1",position="계약직",status="ACTIVE")
        self.assertEqual(codes(self.terms.roster(**filters)),["001"])
        self.assertEqual(tuple(self.employees.search(**filters).items),(a,))
        self.assertEqual(codes(self.terms.roster(**(filters|{"status":"INACTIVE"}))),["002"])
        self.assertEqual(codes(self.terms.roster(workplace="",position="__other__")),["006"])
        self.assertEqual(codes(self.terms.roster(workplace="",position="")),["007"])

    def test_global_wage_sort_across_pages_current_only_and_missing_last(self):
        # 60 employees: highest wage belongs to the second original page.
        people=[self.employee(f"{n:03}") for n in range(1,61)]
        for idx,wage in ((0,9000),(1,10000),(2,10000),(57,15000),(59,20000)):
            self.terms.register(people[idx].employee_id,replace(DETAILED,hourly_wage_krw=wage))
        self.terms.register(people[4].employee_id,replace(DETAILED,effective_from="2027-05-01",
                                                         effective_to=None,hourly_wage_krw=99000))
        first=self.terms.roster(sort_by="wage",descending=True)
        second=self.terms.roster(sort_by="wage",descending=True,offset=50)
        self.assertEqual(codes(first)[:5],["060","058","002","003","001"])
        self.assertEqual((first.total,len(first.items),len(second.items)),(60,50,10))
        self.assertEqual(len(set(codes(first)+codes(second))),60)
        asc=self.terms.roster(sort_by="wage",limit=5)
        self.assertEqual(codes(asc),["001","002","003","058","060"])
        self.assertEqual(codes(self.terms.roster(sort_by="wage",offset=5))[0],"004")
        self.assertEqual(codes(self.terms.roster(sort_by="code",descending=True,limit=2)),["060","059"])

    def test_ordering_across_repository_chunk_boundary(self):
        # Exercise the bounded 500-ID bulk query limit without 501 slow
        # individual registration transactions; fixture only, no production DB.
        from contextlib import closing
        from app.database.connection import get_connection
        from app.repositories.employee_repository import EmployeeRepository
        from app.models.employee import EmployeeInput
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo=EmployeeRepository(conn)
            for i in range(501):
                repo.insert("b",f"bulk-{i}",EmployeeInput(f"B{i:03}",f"Name {i:03}",
                    "2026-01-01",workplace_code="SS_GN1"))
            conn.commit()
        self.terms.register("bulk-500",replace(DETAILED,hourly_wage_krw=22000))
        first=self.terms.roster(sort_by="wage",descending=True,limit=2)
        self.assertEqual(first.total,501)
        self.assertEqual(codes(first),["B500","B000"])
        self.assertEqual(codes(self.terms.roster(sort_by="wage",descending=True,offset=500)),["B499"])

    def test_date_time_and_text_ordering(self):
        a=self.employee("01",name="Zulu",hired_on="2026-02-01")
        b=self.employee("02",name="alpha",hired_on="2026-01-01")
        c=self.employee("03",name="Beta")
        self.terms.register(a.employee_id,replace(DETAILED,effective_from="2027-01-02",
            **parse_fixed_schedule(7,"22:00","06:00","01:00","01:30")))
        self.terms.register(b.employee_id,replace(DETAILED,**parse_fixed_schedule(7,"10:00","13:00","","")))
        self.terms.register(c.employee_id,VARIABLE)
        self.assertEqual(codes(self.terms.roster(sort_by="name")),["02","03","01"])
        self.assertEqual(codes(self.terms.roster(sort_by="hired_on"))[:1],["02"])
        self.assertEqual(codes(self.terms.roster(sort_by="work_hours")),["02","01","03"])
        self.assertEqual(codes(self.terms.roster(sort_by="daily",descending=True)),["01","02","03"])
        self.assertEqual(codes(self.terms.roster(sort_by="weekly")),["02","01","03"])
        self.assertEqual(codes(self.terms.roster(sort_by="contract_start",descending=True))[0],"01")
        for col in COLUMNS:
            for direction in (True,False):
                self.assertEqual(self.terms.roster(sort_by=col.key,descending=direction).total,3)

    def test_invalid_filter_sort_and_branch_delete_protection(self):
        a=self.employee("001")
        b=self.employee("002")
        self.employees.delete(b.employee_id,expected_revision=b.revision)
        self.write("INSERT INTO branches(branch_id,branch_code,name) VALUES('other','OTHER','Other')")
        self.write("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on,workplace_code) VALUES('foreign','other','001','Foreign','2020-01-01','SS_GN1')")
        for service in (self.terms.roster,self.employees.search):
            for opts in ({"search_target":"bad"},{"position":"bad"},{"workplace":"bad"},
                         {"sort_by":"wage;DROP TABLE employees"},{"descending":1}):
                with self.subTest(opts=opts),self.assertRaises(EmployeeValidationError):
                    service(**opts)
        self.assertEqual(codes(self.terms.roster(sort_by="name",workplace="SS_GN1")),["001"])
        self.assertEqual(self.employees.search(sort_by="name").items,(a,))
        self.elapsed+=11
        with self.assertRaises(SessionRequired):
            self.terms.roster(sort_by="wage")


class ScopedAuditTests(RosterFixture):
    def test_only_selected_employee_and_all_contract_versions(self):
        a=self.employee("A",name="PRIVATE EMPLOYEE A",phone="01099999999")
        b=self.employee("B")
        t=self.terms.register(a.employee_id,DETAILED)
        self.terms.change(t.term_id,replace(t.as_input(),effective_from="2027-01-10",hourly_wage_krw=19000),expected=t)
        self.terms.register(b.employee_id,DETAILED)
        self.employees.update(a.employee_id,replace(a.as_input(),name="PRIVATE EDIT"),expected_revision=a.revision)
        viewer=AdminAuditQueryService(self.access)
        rows=viewer.load(AuditQuery(employee_id=a.employee_id)).rows
        self.assertEqual(len(rows),5) # registration, correction, original/new contract events
        self.assertEqual({r.category for r in rows},{"직원 관리","근로계약 관리"})
        self.assertEqual(len(viewer.load(AuditQuery(category="employees",employee_id=a.employee_id)).rows),2)
        self.assertEqual(len(viewer.load(AuditQuery(category="employment_terms",employee_id=a.employee_id)).rows),3)
        self.assertEqual(viewer.load(AuditQuery(category="admin_auth",employee_id=a.employee_id)).rows,())
        self.assertEqual(len(viewer.load(AuditQuery(employee_id=b.employee_id)).rows),2)
        self.assertNotIn("PRIVATE",repr(rows))
        self.assertNotIn("01099999999",repr(rows))
        self.assertNotIn("010-9999-9999",repr(rows))
        self.assertEqual(viewer.load(AuditQuery(employee_id=a.employee_id,search="nobody")).rows,())
        self.assertEqual(viewer.load(AuditQuery(employee_id=a.employee_id,page=1)).rows,())

    def test_permission_branch_and_expiry(self):
        a=self.employee("001")
        self.access.register_additional_admin("manager","Manager",NEW_PASSWORD,NEW_PASSWORD)
        auth=self.auth()
        manager=AdminSessionAccess(auth,auth.login("manager",NEW_PASSWORD))
        with self.assertRaises(AdminPermissionDenied):
            AdminAuditQueryService(manager).load(AuditQuery(employee_id=a.employee_id))
        self.write("INSERT INTO branches(branch_id,branch_code,name) VALUES('other','OTHER','Other')")
        self.write("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('foreign','other','X','X','2020-01-01')")
        with self.assertRaises(AuditQueryUnavailable):
            AdminAuditQueryService(self.access).load(AuditQuery(employee_id="foreign"))
        self.elapsed+=11
        with self.assertRaises(SessionRequired):
            AdminAuditQueryService(self.access).load(AuditQuery(employee_id=a.employee_id))


class ControllerTests(unittest.TestCase):
    def test_search_sort_page_and_reset_state(self):
        page=object.__new__(EmployeesPage)
        page._visible=True; page.operation=Mock(); page.form=None; page.terms_view=None
        page._criteria={}; page._filters=("",None); page._offset=0; page._total=60
        page._load=Mock(return_value=True); page._update_headings=Mock()
        def variable(value):
            var=Mock()
            state=[value]
            var.get.side_effect=lambda:state[0]
            var.set.side_effect=lambda v:state.__setitem__(0,v)
            return var
        page.keyword=variable("Kim"); page.search_target=variable("이름")
        page.workplace=variable(WORKPLACES["BT_GN1"]);page.position=variable("정규직")
        page.status=variable("재직")
        self.assertTrue(page.refresh())
        _,kwargs=page._load.call_args
        self.assertEqual(kwargs,dict(search_target="name",workplace="BT_GN1",position="정규직",sort_by=None,descending=False))
        self.assertEqual(page._load.call_args.args,("Kim","ACTIVE",0))
        page._criteria=dict(kwargs);page._filters=("Kim","ACTIVE")
        self.assertTrue(page.sort_column("wage"))
        self.assertEqual(page._load.call_args.kwargs["sort_by"],"wage")
        self.assertFalse(page._load.call_args.kwargs["descending"])
        page._criteria=dict(page._load.call_args.kwargs)
        self.assertTrue(page.sort_column("wage"))
        self.assertTrue(page._load.call_args.kwargs["descending"])
        page._criteria=dict(page._load.call_args.kwargs)
        self.assertTrue(page.turn_page(1))
        self.assertEqual(page._load.call_args.args,("Kim","ACTIVE",50))
        self.assertTrue(page._load.call_args.kwargs["descending"])
        self.assertTrue(page.reset())
        self.assertEqual(page._load.call_args.args,("",None,0))
        self.assertEqual(page._load.call_args.kwargs,dict(search_target="all",workplace=None,position=None,sort_by=None,descending=False))

    def test_detail_double_click_and_heading_ignored(self):
        page=object.__new__(EmployeesPage)
        page.table=Mock();page._rows={"id":object()};page.open_detail=Mock(return_value=True)
        event=Mock(x=1,y=1)
        page.table.tree.identify_region.return_value="heading"
        self.assertFalse(page._double_click(event))
        page.open_detail.assert_not_called()
        page.table.tree.identify_region.return_value="cell"
        page.table.tree.identify_row.return_value="id"
        self.assertTrue(page._double_click(event))
        page.table.tree.selection_set.assert_called_once_with("id")
        page.open_detail.assert_called_once()

    def test_scoped_audit_cannot_reset_employee(self):
        from app.gui.pages.audit import AuditPage
        page=object.__new__(AuditPage)
        page.employee_id="exact-employee"
        page._visible=True;page._clear=Mock()
        page.query_loader=Mock(return_value=Mock(rows=(),has_next=False))
        page.table=Mock();page.prev_button=Mock();page.next_button=Mock();page.status_label=Mock()
        self.assertTrue(page._load(AuditQuery(employee_id="different",page=1)))
        self.assertEqual(page.query_loader.call_args.args[0].employee_id,"exact-employee")


@unittest.skipIf(tk is None,"Tkinter unavailable")
class RealRosterNavigationTests(RosterFixture):
    def setUp(self):
        super().setUp()
        self.access.register_additional_admin("manager","Manager",NEW_PASSWORD,NEW_PASSWORD)
        a=self.employee("001",name="Alpha")
        self.a=a;self.b=self.employee("002",name="Beta",workplace_code="BT_GN1")
        self.terms.register(a.employee_id,DETAILED)
        self.terms.register(self.b.employee_id,VARIABLE)
        try:
            self.root=tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical display")
        self.errors=[]
        self.root.report_callback_exception=lambda *args:self.errors.append(args)
        self.addCleanup(lambda:self.assertFalse(self.errors))
        self.access.auth.logout()
        from app.gui.auth_controller import AuthController
        from app.gui.context import AdminContext,AdminSettings
        self.controller=AuthController(self.root,self.access.auth,initial="employees",
              context=AdminContext(AdminSettings(self.db,"BR"),self.access.auth))
        self.addCleanup(self.controller.close)

    def login(self,username="owner",password=PASSWORD):
        self.assertIsNone(self.controller.submit_login(username,password))
        self.root.geometry("1200x800");self.root.update()
        return self.controller.app.pages["employees"]

    def test_super_detail_edit_contract_and_scoped_audit_return(self):
        p=self.login()
        p.keyword.set("Alp");p.search_target.set("이름");p.workplace.set(WORKPLACES["SS_GN1"])
        self.assertTrue(p.refresh())
        self.assertEqual(p.table.tree.get_children(),(self.a.employee_id,))
        self.assertIn("검색 결과 1명",p.message.cget("text"))
        self.assertTrue(p.sort_column("wage"))
        self.assertIn("▲",p.table.tree.heading("wage","text"))
        p.table.tree.selection_set(self.a.employee_id)
        self.assertTrue(p.open_detail())
        detail=p.terms_view
        self.assertIn("Alpha",detail.title_label.cget("text"))
        self.assertIn("전화번호",detail.employee_info.cget("text"))
        self.assertTrue(p._edit_from_detail())
        p.form.values["name"].set("Alpha edited")
        with patch("app.gui.pages.employees.confirm_save",return_value=True):
            self.assertTrue(p.save())
        self.assertTrue(detail.winfo_manager())
        self.assertIn("Alpha edited",detail.title_label.cget("text"))
        self.assertTrue(p._open_employee_audit())
        audit=p.audit_view
        self.assertEqual(audit._query.employee_id,self.a.employee_id)
        self.assertEqual(len(audit._rows),3)
        self.assertTrue(audit.reset())
        self.assertEqual(audit._query.employee_id,self.a.employee_id)
        self.assertTrue(p._return_from_audit())
        self.assertTrue(p._return_from_terms())
        self.assertEqual(p.keyword.get(),"Alp")
        self.assertEqual(p.table.tree.selection(),(self.a.employee_id,))
        self.assertTrue(p.reset())
        self.assertEqual(len(p.table.tree.get_children()),2)

    def test_general_admin_detail_no_audit_and_logout_clears(self):
        p=self.login("manager",NEW_PASSWORD)
        p.table.tree.selection_set(self.a.employee_id)
        self.assertTrue(p.open_detail())
        self.assertIsNone(p.terms_view.employee_audit_button)
        self.assertFalse(p._open_employee_audit())
        detail=p.terms_view
        self.controller.app.logout_button.invoke()
        self.root.update()
        self.assertIsNone(self.controller.app)
        self.assertIsNone(p.terms_view)
        self.assertFalse(p._rows)
        self.assertFalse(detail._rows)
        self.assertIsNone(detail.employee_id)
        self.assertFalse(self.errors)


if __name__=="__main__":
    unittest.main()
