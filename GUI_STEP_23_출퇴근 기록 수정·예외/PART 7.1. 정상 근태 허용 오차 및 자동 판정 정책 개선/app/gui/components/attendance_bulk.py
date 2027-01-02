"""One review window, one explicit approval for all eligible rows in the preview."""
from collections import Counter, defaultdict
from tkinter import messagebox

from app.gui.attendance_table import WORKPLACE_FILTERS
from app.gui.components import button
from app.gui.components.attendance_decision import Editor, BLUE
from app.gui.components.table import DataTable, TableColumn
from app.services.attendance_bulk import AttendanceBulkConfirmationService, Preview, require
from app.services.attendance_review_service import Item

STATES = {"ready":"확정 예정","review":"검토 필요","done":"기확정","success":"성공","failed":"실패"}
MODES = {"day":"일별 확정","week":"주별 확정"}


def summary(rows):
    counts = Counter(r.state for r in rows)
    details = [f"{label} {n}건" for label in ("정상 근무","허용 범위 내 정상")
               if (n:=sum(x.state=="ready" and x.note==label for x in rows))]
    return "   ·   ".join(details+[f"전체 {len(rows):,}건"] +
                        [f"{title} {counts[key]:,}건" for key,title in STATES.items() if counts[key]])


class AttendanceBulkPreviewDialog:
    @staticmethod
    def ask(parent, preview):
        scope = next(k for k,v in WORKPLACE_FILTERS.items() if v==preview.site)
        n = len({x.employee for x in preview.rows if x.state=="ready"})
        return messagebox.askyesno("일괄 확정 미리보기",
            f"{scope}   {preview.first} ~ {preview.last}\n{summary(preview.rows)}\n\n"
            f"{preview.policy.label()}\n"
            f"선택 행과 관계없이 {n}명의 확정 예정 건을 모두 처리합니다.\n"
            "직원별로 저장하며 변경 충돌이 발생한 직원은 제외합니다.\n계속하시겠습니까?",
            parent=parent, default="no")


class AttendanceBulkConfirmationPage(Editor):
    def __init__(self,page):
        super().__init__(page,None,"근태 일괄 확정")
        edits = page.service.edits
        self.service = AttendanceBulkConfirmationService(edits.access,now=edits.now)
        self.preview = None
        dates = self.line()
        self.first = self.calendar(dates,"시작일")
        self.last = self.calendar(dates,"종료일")
        self.first.set(page.start.get())
        self.last.set(page.end.get())
        bar = self.line()
        self.site = self.choice(bar,"소속 지점",{v:k for k,v in WORKPLACE_FILTERS.items()},23)
        self.site.choose(WORKPLACE_FILTERS[page.workplace.get()])
        self.mode = self.choice(bar,"처리",MODES)
        button(bar,"미리보기",lambda:self.guard(self.load),width=10).pack(side="right")
        self.caption = self.text("주별은 마지막 날이 조회 기간에 속하는 계약 주 전체를 처리합니다.")
        self.total = self.text("기간과 지점을 확인하고 미리보기를 누르세요.",BLUE)
        self.staff = self.table([("사번",90),("직원",130),("확정 예정",95),("검토 필요",95),
                                 ("기확정",90),("성공",80),("실패",80)],5)
        self.staff.tree.bind("<<TreeviewSelect>>",lambda e:self.detail())
        bar = self.line()
        self.filter = self.choice(bar,"상세 표시",{False:"전체",True:"검토·실패만"})
        self.filter.bind("<<ComboboxSelected>>",lambda e:self.render())
        for name,action in (("근태 검토","review"),("일별 판정","judge"),("개별 확정","confirm")):
            button(bar,name,lambda k=action:self.guard(lambda:self.open_row(k)),
                   variant="secondary",width=10).pack(side="right",padx=3)
        self.days = self.table([("일자·기간",200),("상태",100),("내용",485)],5)
        self.days.tree.bind("<Double-1>",lambda e:self.guard(lambda:self.open_row("review")))
        self.submit = self.save_button
        self.submit.configure(text="일괄 확정",width=10,state="disabled")
        for var in (self.first,self.last):
            var.trace_add("write",self.clear)
        for w in (self.mode,self.site):
            w.bind("<<ComboboxSelected>>",self.clear)
        self.visible = {}
        self.groups = {}

    def table(self,columns,height):
        t = DataTable(self.body,[TableColumn("col"+str(i),name,width) for i,(name,width) in enumerate(columns)],height=height)
        t.pack(fill="both",expand=True,padx=8)
        t.tree.tag_configure("review",background="#FFF3E4",foreground="#914308")
        t.tree.tag_configure("failed",background="#FFE9E9",foreground="#9A2424")
        t.tree.tag_configure("success",background="#E9F8EF",foreground="#12603A")
        return t

    def clear(self,*_):
        self.preview = None
        self.visible = {}
        self.groups = {}
        self.staff.set_rows([])
        self.days.set_rows([])
        self.total.configure(text="조건이 바뀌었습니다. 다시 조회하세요.")
        self.submit.configure(state="disabled")

    def params(self):
        return self.first.get(),self.last.get(),self.site.value(),self.mode.value()

    def load(self):
        self.clear()
        self.filter.choose(False)
        self.preview = self.page.run(lambda:self.service.preview(*self.params()))
        self.caption.configure(text=self.preview.policy.label()+"\n주별은 주 마지막 날 기준입니다. 저장은 표시 필터와 관계없이 전체 확정 예정 건에 적용됩니다.")
        self.render()

    def render(self):
        if self.preview is None:
            return
        self.total.configure(text=summary(self.preview.rows))
        only = self.filter.value()
        groups = defaultdict(list)
        for r in self.preview.rows:
            groups[r.employee].append(r)
        self.groups = {k:v for k,v in groups.items() if not only or any(x.state in ("review","failed") for x in v)}
        rows = []
        for key,items in self.groups.items():
            counts = Counter(x.state for x in items)
            rows.append((key,(items[0].code,items[0].name,*(counts[k] for k in STATES))))
        self.staff.set_rows(rows)
        if rows and not self.staff.selected_ids():
            self.staff.tree.selection_set(rows[0][0])
        self.detail()
        enabled = isinstance(self.preview,Preview) and not only and any(x.state=="ready" for x in self.preview.rows)
        self.submit.configure(state="normal" if enabled else "disabled")

    def detail(self):
        selected = next(iter(self.staff.selected_ids()),None)
        items = self.groups.get(selected,[])
        self.visible = {x.first:x for x in items if not self.filter.value() or x.state in ("review","failed")}
        self.days.set_rows([(key,(key if key==r.last else key+" ~ "+r.last,STATES[r.state],r.note))
                            for key,r in self.visible.items()])
        for key,r in self.visible.items():
            self.days.tree.item(key,tags=(r.state,))

    def open_row(self,action):
        r = self.visible.get(next(iter(self.days.selected_ids()),None))
        require(r,"상세 일자를 선택하세요.")
        page = self.page
        self.close()
        page.start.set(r.first)
        page.end.set(r.last)
        page.keyword.set(r.code)
        page.kind.set("전체")
        page.workplace.set("전체")
        page.refresh()
        person = next((p for p in page.people if p.key==r.employee),None)
        if not person:
            return
        key = next((k for k,x in page.rows.items() if x.person.key==r.employee),None)
        if key:
            page.page_index = list(page.rows).index(key)//200
            page.render()
            page.table.tree.selection_set(key)
            page.table.tree.see(key)
        if action!="review":
            from app.gui.components.attendance_confirmation import AttendanceConfirmPanel
            from app.gui.components.attendance_decision import JudgmentDialog
            page.run(lambda:None)
            dialog = AttendanceConfirmPanel if action=="confirm" else JudgmentDialog
            page.dialog = dialog(page,Item("bulk",person,r.anchor if r.first!=r.last else r.first,()))

    def save(self):
        p = self.preview
        require(isinstance(p,Preview) and not self.filter.value() and
                self.params()==(p.first,p.last,p.site,p.mode),"미리보기를 다시 조회하세요.")
        reason = self.reason.get().strip()
        require(reason,"처리 사유를 입력하세요.")
        if not AttendanceBulkPreviewDialog.ask(self,p) or not self.winfo_exists():
            return
        self.submit.configure(state="disabled")
        self.preview = None
        def progress(n,total):
            self.caption.configure(text=f"직원별 처리 중   {n} / {total}명")
            self.update_idletasks()
        self.preview = self.page.run(lambda:self.service.execute(p,reason,progress=progress))
        self.caption.configure(text="처리 결과   ·   일괄 처리 ID  "+self.preview.batch_id)
        self.render()
        self.page.refresh()
