"""Main Tk window and lazy, reusable page navigation."""
import tkinter as tk
from functools import partial

from app.gui.navigation import NavigationModel, PAGES
from app.gui.page_navigator import PageNavigator, PageTransitionError, PageRecoveryError
from app.models.auth import AdminSession, AuthError, AuthUnavailable, SessionRequired, can_manage_accounts, SUPER_ADMIN
from app.gui.page_registry import build_page_factories
from app.gui.theme import BG, Theme
from app.gui.components.header import HeaderAction
from app.gui.window_layout import MainLayout, configure_main_window
from app.services.admin_session_access import AdminSessionAccess


def _identity_label(session):
    if not isinstance(session, AdminSession):
        return "관리자 인증 완료"  # Context-free test shell only.
    def compact(value, length):
        safe = "".join(c if c.isprintable() else " " for c in value)
        return safe if len(safe) <= length else safe[:length-1] + "…"
    caption = "최고 관리자" if session.role == SUPER_ADMIN else "관리자"
    return f"{caption}: {compact(session.display_name, 16)} ({compact(session.username, 16)})"


class AdminApplication(tk.Frame):
    def __init__(self, root, *, authorize, on_logout, on_change_password, on_manage_accounts=None, initial="home", factories=None, context=None):
        session = authorize()  # Fail before constructing any protected widgets.
        self.context = context
        self.session_access = None
        if context is not None:
            # A real DB context always requires its own valid, bound session;
            # a permissive injected callback alone cannot authorize DB pages.
            if not isinstance(session, AdminSession):
                raise SessionRequired("관리자 로그인이 필요합니다.")
            session = context.auth.require_session(expected_session=session)
            self.session_access = AdminSessionAccess(context.auth, session)
            authorize = self.session_access.require_session
        self.session = session
        self.authorize = authorize
        self.on_logout = on_logout
        self.on_change_password = on_change_password
        self.on_manage_accounts = (on_manage_accounts if not isinstance(session, AdminSession)
                                   or can_manage_accounts(session.role) else None)
        self._access_failed = False
        self._closed = False
        self._denial_job = None
        self._initializing = True
        super().__init__(root, bg=BG, bd=0)
        self.root = root
        self.theme = Theme(root)
        # Context-free / legacy-v1 shells retain a data-free placeholder for
        # compatibility. In real v2 operation only SUPER_ADMIN sees audit.
        self._audit_hidden = (context is not None and session.role is not None
                              and session.role != SUPER_ADMIN)
        if self._audit_hidden and initial == "audit":
            initial = "home"
        self.navigation = NavigationModel(
            pages=tuple(p for p in PAGES if not (self._audit_hidden and p.key == "audit")),
            initial=initial)
        self._factories = build_page_factories()
        overrides = dict(factories or {})
        if set(overrides) - set(self._factories):
            raise ValueError("Factory provided for an unknown page")
        self._factories.update(overrides)
        self._dashboard_service = None
        if context is not None and "home" not in overrides:
            from app.services.dashboard_service import DashboardService
            self._dashboard_service = DashboardService(context.settings.db_path, self.session_access)
            from app.services.attendance_alert import AttendanceAlertService
            def alert_summary():
                return self._load_protected(AttendanceAlertService(self.session_access).summary)
            self._factories["home"] = partial(self._factories["home"], summary_loader=self.refresh_dashboard, alert_loader=alert_summary if session.role is not None else None,
                                                show_audit=not self._audit_hidden)
        self._employee_service = None
        self._employment_term_service = None
        if context is not None and session.role is not None and "employees" not in overrides:
            from app.services.employee_service import EmployeeService
            from app.services.employment_term_service import EmploymentTermService
            self._employee_service = EmployeeService(self.session_access, require_profile=True)
            self._employment_term_service = EmploymentTermService(self.session_access)
            self._factories["employees"] = partial(
                self._factories["employees"], operation=self.employee_operation,
                authorize=self._require_access, term_operation=self.employment_term_operation,
                audit_loader=self.refresh_audit if session.role == SUPER_ADMIN and "audit" not in overrides else None,
                authorize_audit=self.authorize_audit_detail if session.role == SUPER_ADMIN and "audit" not in overrides else None)
        self._schedule_service = None
        self._calendar_service = None
        self._editor_service = None
        self._substitution_service = None
        if context is not None and session.role is not None and "schedules" not in overrides:
            from app.services.schedule_generation_service import ScheduleGenerationService
            from app.services.calendar_query_service import CalendarQueryService
            from app.gui.pages.schedule_workspace import ScheduleWorkspacePage
            from app.services.schedule_editor_service import ScheduleEditorService
            from app.services.substitution_service import SubstitutionService
            self._substitution_service = SubstitutionService(self.session_access)
            self._editor_service = ScheduleEditorService(self.session_access)
            self._schedule_service = ScheduleGenerationService(self.session_access)
            self._calendar_service = CalendarQueryService(self.session_access)
            from app.services.schedule_comparison_service import ScheduleComparisonService
            self._comparison_service = ScheduleComparisonService(self.session_access)
            self._factories["schedules"] = partial(ScheduleWorkspacePage,
                operation=self.schedule_operation, query_loader=self.refresh_schedule_calendar,
                comparison_loader=self.refresh_comparison, attendance_factory=self.comparison_attendance,
                edit_operation=self.edit_schedule, substitution_operation=self.substitution_operation,
                authorize=self._require_access)
            if self._employee_service is not None:
                self._factories["employees"] = partial(
                    self._factories["employees"], calendar_loader=self.refresh_schedule_calendar,
                    comparison_loader=self.refresh_comparison, attendance_factory=self.comparison_attendance,
                    edit_operation=self.edit_schedule, substitution_operation=self.substitution_operation)
        self._card_service = None
        if context is not None and session.role is not None:
            from app.services.rfid_card_service import RfidCardService
            from app.gui.card_registration import RegistrationLock
            self._card_service = RfidCardService(self.session_access)
            lock_factory=lambda: RegistrationLock(context.settings.db_path, context.settings.config_path)
            if "cards" not in overrides:
                self._factories["cards"] = partial(
                    self._factories["cards"], operation=self.card_operation,
                    authorize=self._require_access, lock_factory=lock_factory)
            if "employees" not in overrides:
                self._factories["employees"] = partial(
                    self._factories["employees"], card_operation=self.card_operation, lock_factory=lock_factory)
        self._attendance_query_service = None
        self._pending_attendance_employee = None
        if context is not None and session.role is not None and "attendance" not in overrides:
            from app.services.attendance_query_service import AttendanceQueryService
            self._attendance_query_service = AttendanceQueryService(self.session_access)
            self._factories["attendance"] = partial(
                self._factories["attendance"], query_loader=self.refresh_attendance,
                event_loader=self.refresh_attendance_events, detail_loader=self.refresh_attendance_event_detail,
                authorize=self._require_access, can_reveal=session.role == SUPER_ADMIN,
                scope_request=lambda:self._pending_attendance_employee)
            if self._employee_service is not None:
                self._factories["employees"] = partial(
                    self._factories["employees"], attendance_opener=self.open_employee_attendance)
        if context is not None and session.role is not None and "payroll_policy" not in overrides:
            from app.services.minimum_wage_service import MinimumWageService
            self._factories["payroll_policy"] = partial(self._factories["payroll_policy"],
                service=MinimumWageService(self.session_access), run=self._load_protected)
        if context is not None and session.role is not None and "attendance_review" not in overrides:
            from app.services.attendance_review_service import AttendanceReviewService
            self._factories["attendance_review"] = partial(
                self._factories["attendance_review"], service=AttendanceReviewService(self.session_access),
                run=self._load_protected)
        self._audit_service = None
        if context is not None and session.role == SUPER_ADMIN and "audit" not in overrides:
            from app.services.admin_audit_query import AdminAuditQueryService
            self._audit_service = AdminAuditQueryService(self.session_access)
            self._factories["audit"] = partial(
                self._factories["audit"], query_loader=self.refresh_audit,
                authorize_detail=self.authorize_audit_detail)
        self._system_status_service = None
        if context is not None:
            from app.services.system_status_service import SystemStatusService
            self._system_status_service = SystemStatusService(
                context.settings.db_path, getattr(context.settings, "backup_dir", None))
            if "system" not in overrides:
                self._factories["system"] = partial(self._factories["system"],
                                                     status_loader=self.refresh_system_status)
        self.pack(fill="both", expand=True)
        actions = []
        if self.on_manage_accounts is not None:
            actions.append(HeaderAction("accounts", "관리자 계정", self.open_account_management))
        actions.extend((
            HeaderAction("password", "비밀번호 변경", self.open_password_change),
            HeaderAction("logout", "로그아웃", self.on_logout, primary=True),
        ))
        self.layout = MainLayout(
            self, self.theme, self.navigation.pages, self.show_page,
            actions=tuple(actions),
            state=_identity_label(self.session), detail="시스템 상태 점검: 미연동", authenticated=True,
        )
        self.layout.pack(fill="both", expand=True)
        self.header = self.layout.header
        self.sidebar = self.layout.sidebar
        self.status_bar = self.layout.status_bar
        self.content = self.layout.content
        # Stable public attributes used by existing views/controllers/tests.
        self.nav_buttons = self.sidebar.buttons
        self.title_label = self.header.title_label
        self.description_label = self.header.description_label
        self.password_button = self.header.buttons["password"]
        self.accounts_button = self.header.buttons.get("accounts")
        self.logout_button = self.header.buttons["logout"]

        self.navigator = PageNavigator(self.navigation, self._create_page, self.layout.show_selection)
        self.pages = self.navigator.pages
        self._navigation_error_detail = None
        self._initializing = True
        try:
            if self._system_status_service is not None:
                self.status_bar.start_clock()
                if initial != "system" or "system" in overrides:
                    self.refresh_system_status()
            self.show_page(initial)
            configure_main_window(root, self.layout, title="RFID 출퇴근 관리 | 관리자")
        except BaseException:
            self.destroy()
            raise
        finally:
            self._initializing = False

    @property
    def active_key(self):
        return self.navigator.active_key

    def _create_page(self, spec):
        self._require_access()
        # Remove widgets left behind by a partially failed constructor.
        before = set(self.content.winfo_children())
        try:
            return self._factories[spec.key](self.content, self.theme, spec, self.show_page)
        except Exception:
            for child in self.content.winfo_children():
                if child not in before:
                    child.destroy()
            raise

    def _deny_access(self, exc):
        if self._closed or self._access_failed:
            return
        self._access_failed = True
        if self._initializing:
            return
        # Hide immediately, then return to login outside the page lifecycle
        # stack. Destroying a page from its own on_show/refresh is unsafe.
        self.pack_forget()
        self._denial_job = self.after_idle(self._deliver_denial, str(exc))

    def _deliver_denial(self, message):
        self._denial_job = None
        if not self._closed and self._access_failed:
            self.on_logout(message)

    def _require_access(self):
        if self._closed or self._access_failed:
            raise SessionRequired("관리자 로그인이 필요합니다. 다시 로그인하세요.")
        try:
            session = self.authorize()
            if isinstance(self.session, AdminSession) and session is not self.session:
                raise SessionRequired("관리자 세션이 변경되었습니다. 다시 로그인하세요.")
            return session
        except AuthError as exc:
            self._deny_access(exc)
            raise
        except Exception:
            failure = AuthUnavailable("관리자 세션을 확인할 수 없습니다. 다시 로그인하세요.")
            self._deny_access(failure)
            raise failure from None

    def open_account_management(self):
        if self.on_manage_accounts is None:
            return False
        try:
            self._require_access()
        except AuthError:
            return False
        self.on_manage_accounts()
        return True

    def open_password_change(self):
        try:
            self._require_access()
        except AuthError:
            return False
        self.on_change_password()
        return True

    def show_page(self, key):
        """Authorize before any route and again after page lifecycle hooks."""
        try:
            self._require_access()
            if key == "audit" and self._audit_hidden:
                from app.gui.styles import DANGER
                detail = self.status_bar.detail_label
                if self._navigation_error_detail is None:
                    self._navigation_error_detail = (detail.cget("text"), detail.cget("fg"))
                detail.configure(text="감사 로그는 최고 관리자만 조회할 수 있습니다.", fg=DANGER)
                return False
            changed = self.navigator.show(key)
            self._require_access()
        except AuthError:
            if self._initializing:
                raise
            return False
        except PageRecoveryError as exc:
            if self._initializing:
                raise
            if not self._access_failed:
                self.on_logout(str(exc))
            return False
        except PageTransitionError as exc:
            if self._initializing:
                raise
            if self._access_failed:
                return False
            try:
                self._require_access()
            except AuthError:
                return False
            detail = self.status_bar.detail_label
            if self._navigation_error_detail is None:
                self._navigation_error_detail = (detail.cget("text"), detail.cget("fg"))
            from app.gui.styles import DANGER
            detail.configure(text=str(exc), fg=DANGER)
            return False
        if changed and self._navigation_error_detail is not None:
            detail, color = self._navigation_error_detail
            self.status_bar.detail_label.configure(text=detail, fg=color)
            self._navigation_error_detail = None
        return changed

    def _load_protected(self, loader):
        self._require_access()
        try:
            result = loader()
        except AuthError as exc:
            self._deny_access(exc)
            raise
        except Exception:
            # A data/query error may actually be a lost authentication DB.
            self._require_access()
            raise
        self._require_access()
        return result

    def employee_operation(self, method, *args, **kwargs):
        """Route page operations through the session-bound service only."""
        self._require_access()
        if self._employee_service is None or method not in (
                "branch_info", "search", "get", "register", "update", "delete"):
            raise SessionRequired("직원 관리 기능에 접근할 수 없습니다.")
        call = lambda: getattr(self._employee_service, method)(*args, **kwargs)
        # The write service checks the session before commit in its own
        # transaction. Do not turn a committed write into a reported failure
        # by issuing an extra, potentially failing post-commit read.
        if method in ("register", "update", "delete"):
            try:
                return call()
            except AuthError as exc:
                self._deny_access(exc)
                raise
        return self._load_protected(call)

    def employment_term_operation(self, method, *args, **kwargs):
        """Session-bound contract operations for STEP 19.10/11."""
        self._require_access()
        if self._employment_term_service is None or method not in (
                "overview", "roster", "register", "update", "change", "renew",
                "preview_register", "preview_update", "preview_change", "preview_renew"):
            raise SessionRequired("근로계약 관리 기능에 접근할 수 없습니다.")
        call = lambda: getattr(self._employment_term_service, method)(*args, **kwargs)
        if method in ("register", "update", "change", "renew"):
            try:
                # Do not re-read session state after a committed mutation and
                # mistakenly report it as failed. The service validates at commit.
                return call()
            except AuthError as exc:
                self._deny_access(exc)
                raise
        return self._load_protected(call)

    def substitution_operation(self, method, *args, **kwargs):
        self._require_access()
        reads = ("people", "originals", "load", "preview", "search")
        if self._substitution_service is None or method not in reads + ("register","modify","replace","cancel"):
            raise SessionRequired("대타근무 관리에 접근할 수 없습니다.")
        def call():
            return getattr(self._substitution_service, method)(*args, **kwargs)
        if method in reads:
            return self._load_protected(call)
        try:
            return call()
        except AuthError as exc:
            self._deny_access(exc)
            raise

    def edit_schedule(self, method, *args, **kwargs):
        self._require_access()
        if self._editor_service is None or method not in ("load_day","change"):
            raise SessionRequired("일정 편집에 접근할 수 없습니다.")
        if method=="load_day":
            return self._load_protected(lambda:self._editor_service.load_day(*args,**kwargs))
        try:
            return self._editor_service.change(*args,**kwargs)
        except AuthError as exc:
            self._deny_access(exc)
            raise

    def refresh_comparison(self,criteria):
        return self._load_protected(lambda:self._comparison_service.month(criteria))

    def comparison_attendance(self,parent,record):
        from app.gui.pages.attendance import AttendancePage
        scope=self._load_protected(lambda:self._attendance_query_service.employee_scope(record.employee_id))
        return AttendancePage(parent,self.theme,next(p for p in PAGES if p.key=="attendance"),
                self.show_page,query_loader=self.refresh_attendance,authorize=self._require_access,
                event_loader=self.refresh_attendance_events,detail_loader=self.refresh_attendance_event_detail,
                can_reveal=self.session.role==SUPER_ADMIN,scope_request=lambda:scope)

    def refresh_schedule_calendar(self, criteria):
        self._require_access()
        if self._calendar_service is None:
            raise SessionRequired("근무 달력 기능에 접근할 수 없습니다.")
        return self._load_protected(lambda:self._calendar_service.month(criteria))

    def schedule_operation(self, method, *args, **kwargs):
        self._require_access()
        if self._schedule_service is None or method not in ("targets","preview","apply"):
            raise SessionRequired("근무 일정 관리 기능에 접근할 수 없습니다.")
        call=lambda:getattr(self._schedule_service,method)(*args,**kwargs)
        if method=="apply":
            try:
                return call()
            except AuthError as exc:
                self._deny_access(exc)
                raise
        return self._load_protected(call)

    def card_operation(self, method, *args, **kwargs):
        """Only the authenticated branch-bound card management API."""
        self._require_access()
        if self._card_service is None or method not in ("branch_info", "search", "register", "assignment_target",
                "assignment_employees", "assign", "revoke", "reassign", "incident_target",
                "set_status", "report_incident", "replace_incident", "history_details", "employee_card_target", "register_and_assign", "uid_for_copy"):
            raise SessionRequired("RFID 카드 관리 기능에 접근할 수 없습니다.")
        call = lambda: getattr(self._card_service, method)(*args, **kwargs)
        if method in ("register", "assign", "revoke", "reassign", "set_status", "report_incident", "replace_incident", "register_and_assign"):
            try:
                return call()
            except AuthError as exc:
                self._deny_access(exc)
                raise
        return self._load_protected(call)

    def open_employee_attendance(self, employee_id):
        """Route an authenticated exact employee selection, never a name filter.

        The request is available before the target's on_show, for lazy and cached
        pages alike. Always clear it on failure or after transition.
        """
        from app.models.attendance_query import AttendanceQueryError
        if self._attendance_query_service is None or self.active_key != "employees":
            return False
        try:
            scope = self._load_protected(lambda:self._attendance_query_service.employee_scope(employee_id))
        except (AuthError,AttendanceQueryError):
            return False
        self._pending_attendance_employee = scope
        try:
            return self.show_page("attendance")
        finally:
            self._pending_attendance_employee = None

    def refresh_attendance(self, criteria):
        """Only authenticated read-side queries for the current session/branch."""
        if self._attendance_query_service is None:
            self._require_access()
            raise SessionRequired("출퇴근 기록 조회 기능에 접근할 수 없습니다.")
        return self._load_protected(lambda: self._attendance_query_service.search(criteria))

    def refresh_attendance_events(self, criteria):
        if self._attendance_query_service is None:
            self._require_access()
            raise SessionRequired("RFID 이벤트 조회 기능에 접근할 수 없습니다.")
        return self._load_protected(lambda: self._attendance_query_service.events(criteria))

    def refresh_attendance_event_detail(self, event_id, *, reveal_uid=False):
        if self._attendance_query_service is None:
            self._require_access()
            raise SessionRequired("RFID 이벤트 상세 조회 기능에 접근할 수 없습니다.")
        return self._load_protected(lambda: self._attendance_query_service.event_detail(
            event_id, reveal_uid=reveal_uid))

    def refresh_audit(self, query):
        from app.models.auth import AdminPermissionDenied
        if self._audit_service is None:
            self._require_access()
            raise AdminPermissionDenied()
        return self._load_protected(lambda: self._audit_service.load(query))

    def authorize_audit_detail(self):
        from app.models.auth import AdminPermissionDenied
        if self._audit_service is None:
            self._require_access()
            raise AdminPermissionDenied()
        return self._load_protected(self._audit_service.require_access)

    def refresh_dashboard(self):
        return self._load_protected(self._dashboard_service.load)

    def refresh_system_status(self):
        from app.gui.system_status_view import footer_display
        snapshot = self._load_protected(self._system_status_service.load)
        detail, color = footer_display(snapshot)
        if self._navigation_error_detail is None:
            self.status_bar.detail_label.configure(text=detail, fg=color)
        else:
            self._navigation_error_detail = (detail, color)
        return snapshot

    def destroy(self):
        self._closed = True
        if self._denial_job is not None:
            self.after_cancel(self._denial_job)
            self._denial_job = None
        navigator = getattr(self, "navigator", None)
        if navigator is not None:
            navigator.close()
        super().destroy()
