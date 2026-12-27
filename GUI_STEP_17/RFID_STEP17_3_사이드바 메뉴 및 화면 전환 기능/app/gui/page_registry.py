"""Explicit registration of admin page factories.

Static imports inside the composition function are visible to PyInstaller;
views are still instantiated lazily by AdminApplication on navigation.
"""
from app.gui.navigation import PAGE_KEYS


def build_page_factories():
    from app.gui.pages.home import HomePage
    from app.gui.pages.employees import EmployeesPage
    from app.gui.pages.cards import CardsPage
    from app.gui.pages.attendance import AttendancePage
    from app.gui.pages.schedules import SchedulesPage
    from app.gui.pages.attendance_review import AttendanceReviewPage
    from app.gui.pages.payroll_policy import PayrollPolicyPage
    from app.gui.pages.payroll import PayrollPage
    from app.gui.pages.audit import AuditPage
    from app.gui.pages.system import SystemPage

    factories = {
        "home": HomePage,
        "employees": EmployeesPage,
        "cards": CardsPage,
        "attendance": AttendancePage,
        "schedules": SchedulesPage,
        "attendance_review": AttendanceReviewPage,
        "payroll_policy": PayrollPolicyPage,
        "payroll": PayrollPage,
        "audit": AuditPage,
        "system": SystemPage,
    }
    if set(factories) != set(PAGE_KEYS):
        raise RuntimeError("Admin page registry does not match navigation routes")
    return factories
