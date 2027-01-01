"""Default calendar route and separate, unchanged schedule generation tab."""
import tkinter as tk
from app.gui.pages.base import BasePage
from app.gui.pages.overall_schedule_calendar import OverallScheduleCalendar
from app.gui.pages.schedules import SchedulesPage
from app.gui.pages.employee_schedule_calendar import EmployeeScheduleCalendar
from app.gui.components import button
from app.gui.styles import BG
from app.models.auth import AuthError


class ScheduleWorkspacePage(BasePage):
    def __init__(self,parent,theme,spec,navigate,*,operation,query_loader,authorize,edit_operation=None,substitution_operation=None,comparison_loader=None,attendance_factory=None):
        super().__init__(parent,theme,spec,navigate)
        self.operation,self.query_loader,self.authorize=operation,query_loader,authorize
        self.edit_operation=edit_operation
        self.comparison_loader=comparison_loader
        self.attendance_factory=attendance_factory
        self._visible=False
        self._active_tab=None
        self._generation_page=None
        self._employee_page=None
        self.columnconfigure(0,weight=1)
        self.rowconfigure(1,weight=1)
        tabs=tk.Frame(self,bg=BG)
        tabs.grid(row=0,column=0,sticky="ew",pady=(0,8))
        self.calendar_button=button(tabs,"전체 근무 달력",lambda:self.show_tab("calendar"),variant="primary")
        self.calendar_button.pack(side="left",padx=(0,5))
        self.generation_button=button(tabs,"일정 생성 관리",lambda:self.show_tab("generation"),variant="secondary")
        self.generation_button.pack(side="left")
        self.substitution_operation=substitution_operation
        self._substitution_page=None
        if substitution_operation is not None:
            self.substitution_button=button(tabs,"대타근무 관리",lambda:self.show_tab("substitution"),variant="secondary")
            self.substitution_button.pack(side="left",padx=5)
        self.body=tk.Frame(self,bg=BG)
        self.body.grid(row=1,column=0,sticky="nsew")
        self.body.columnconfigure(0,weight=1)
        self.body.rowconfigure(0,weight=1)
        self.calendar=OverallScheduleCalendar(self.body,theme,spec,navigate,query_loader=query_loader,authorize=authorize,open_employee=self.open_employee,edit_operation=edit_operation,substitution_operation=substitution_operation,
                comparison_loader=comparison_loader,attendance_factory=attendance_factory)

    def _page(self,key):
        if key=="calendar":return self.calendar
        if key=="employee":return self.__dict__.get("_employee_page")
        if key=="substitution":
            if self._substitution_page is None:
                from app.gui.pages.substitutions import SubstitutionListView
                self._substitution_page=SubstitutionListView(self.body,self.theme,self.substitution_operation)
            return self._substitution_page
        if key=="generation":
            if self._generation_page is None:
                self._generation_page=SchedulesPage(self.body,self.theme,self.spec,self.navigate,
                                                     operation=self.operation,authorize=self.authorize)
            return self._generation_page
        return None

    def show_tab(self,key):
        if not self._visible or key not in ("calendar","generation","substitution"):return False
        if key=="substitution" and not self.__dict__.get("substitution_operation"):return False
        try:self.authorize()
        except AuthError:
            self.on_hide()
            return False
        if key==self._active_tab:return True
        target=self._page(key)
        if self._active_tab is not None:
            old=self._page(self._active_tab)
            old.on_hide()   # stops queued generation and invalidates previews
            old.grid_remove()
            if self._active_tab=="employee":
                old.destroy()
                self._employee_page=None
        self._active_tab=key
        target.grid(row=0,column=0,sticky="nsew")
        target.on_show()  # returning to calendar reloads fresh DB data
        self.calendar_button.configure(style="Admin.Primary.TButton" if key=="calendar" else "Admin.Secondary.TButton")
        if self.__dict__.get("substitution_button") is not None:
            self.substitution_button.configure(style="Admin.Primary.TButton" if key=="substitution" else "Admin.Secondary.TButton")
        self.generation_button.configure(style="Admin.Primary.TButton" if key=="generation" else "Admin.Secondary.TButton")
        return True

    def open_employee(self,employee_id,selected_date):
        if not self._visible or self._active_tab!="calendar":return False
        try:self.authorize()
        except AuthError:
            self.on_hide()
            return False
        # Only a row actually present in the current authorized snapshot can open.
        if self.calendar._selected_employee_id()!=employee_id or self.calendar.nav.selected_date!=selected_date:
            return False
        child=EmployeeScheduleCalendar(self.body,self.theme,self.spec,self.navigate,
                employee_id=employee_id,query_loader=self.query_loader,authorize=self.authorize,
                comparison_loader=self.__dict__.get("comparison_loader"),
                attendance_factory=self.__dict__.get("attendance_factory"),
                substitution_operation=self.__dict__.get("substitution_operation"),
                initial_date=selected_date,edit_operation=self.__dict__.get("edit_operation"),on_back=lambda:self.show_tab("calendar"))
        self._employee_page=child
        self.calendar.on_hide()
        self.calendar.grid_remove()
        self._active_tab="employee"
        child.grid(row=0,column=0,sticky="nsew")
        self.calendar_button.configure(style="Admin.Secondary.TButton")
        self.generation_button.configure(style="Admin.Secondary.TButton")
        child.on_show()
        return True

    def on_show(self):
        self._visible=True
        self.show_tab("calendar")

    def on_hide(self):
        self._visible=False
        if self._active_tab is not None:
            page=self._page(self._active_tab)
            page.on_hide()
            page.grid_remove()
            if self._active_tab=="employee":
                page.destroy()
                self._employee_page=None
        self._active_tab=None

    def on_close(self):
        self.on_hide()
        self.calendar.on_close()
        if self._substitution_page is not None:self._substitution_page.on_hide()
        if self._generation_page is not None:self._generation_page.on_close()
