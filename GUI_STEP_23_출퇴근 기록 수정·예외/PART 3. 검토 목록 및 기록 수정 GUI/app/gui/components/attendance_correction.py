"""KST entry and correction dialog. No database access in the view."""
from datetime import datetime
import re
import tkinter as tk
from tkinter import messagebox
from app.gui.components import button,combobox,entry,label
from app.gui.styles import WHITE,MUTED,DANGER,BLUE
from app.infrastructure.system_clock import KST,local_datetime
from app.models.auth import AuthError
from app.services.attendance_correction_service import CorrectionError,AttendanceValidationPolicy

KEEP="기존 휴게 유지"
NONE="휴게 없음 확인"
SPANS="휴게 구간 입력"
UNKNOWN="미확인"
EDIT="시각·휴게 수정"
VOID="기록 무효 처리"
MISSING="퇴근 누락으로 분리"


def stamp(t):
    if t is None:
        return ""
    try:
        return local_datetime(t).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError,OverflowError,OSError):
        return "시각 오류"


def parse(text):
    text=text.strip()
    if re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d(:\d\d)?",text):
        try:
            return int(datetime.fromisoformat(text).replace(tzinfo=KST).timestamp())
        except (OverflowError,ValueError,OSError):
            pass
    raise CorrectionError("날짜와 시각을 YYYY-MM-DD HH:MM 또는 HH:MM:SS까지 입력하세요.")


def duration(seconds):
    h,s=divmod(seconds,3600)
    return f"{h}:{s//60:02}:{s%60:02}"


def rest_text(record):
    if record.no_break_confirmed:
        return "휴게 없음 확인"
    return " / ".join((stamp(b.start_at)+" ~ "+stamp(b.end_at)) if b.start_at is not None
                      else duration(b.duration_seconds)+" (구간 미등록)" for b in record.breaks) or "미확인"


def draft(start,end,mode,text,old):
    a=parse(start)
    b=parse(end) if end.strip() else None
    if b is None and (not old or old.check_out_at is not None):
        raise CorrectionError("퇴근 날짜와 시각을 입력하세요.")
    if b is not None and a>=b:
        raise CorrectionError("퇴근은 출근 이후여야 합니다. 야간근무는 익일 날짜를 입력하세요.")
    data=dict(start=a,end=b)
    known=False
    seconds=0
    if mode==SPANS:
        pairs=[]
        for line in text.splitlines():
            if line.strip():
                times=line.split("~")
                if len(times)!=2:
                    raise CorrectionError("휴게 시작과 종료를 ~ 로 구분하세요.")
                pairs.append(tuple(map(parse,times)))
        if not pairs:
            raise CorrectionError("휴게 구간을 입력하거나 휴게 상태를 선택하세요.")
        data["breaks"]=AttendanceValidationPolicy.breaks(pairs,a,b)
        seconds=sum(y-x for x,y in pairs)
        known=True
    elif mode==NONE:
        if b is None:
            raise CorrectionError("퇴근 시각을 먼저 입력하세요.")
        data["no_break"]=known=True
    elif mode==UNKNOWN:
        if old and b is not None:
            data.update(breaks=[],no_break=False)
    elif mode==KEEP and old:
        known=bool(old.no_break_confirmed or old.breaks)
        for span in old.breaks:
            if span.start_at is not None and (not b or not a<=span.start_at<span.end_at<=b):
                raise CorrectionError("기존 휴게 구간이 근무 범위를 벗어납니다.")
            seconds+=span.duration_seconds
    else:
        raise CorrectionError("휴게 상태를 선택하세요.")
    if b is None:
        return data,"미퇴근 · 순근무 미확정"
    if seconds>b-a:
        raise CorrectionError("휴게시간이 체류시간보다 깁니다.")
    return data,("체류 "+duration(b-a)+"    휴게 "+(duration(seconds) if known else "미확인")+
                 "    순근무 "+(duration(b-a-seconds) if known else "미확정"))


class AttendanceCorrectionDialog(tk.Toplevel):
    def __init__(self,page,item,original):
        super().__init__(page)
        self.page,self.item=page,item
        self.old,ci,co=original
        old=self.old
        self.evidence=bool(item and item.key.startswith("e:"))
        self.title("근태 기록 수정" if old else "누락 근무 보완")
        self.transient(page.winfo_toplevel())
        self.configure(bg=WHITE)
        self.geometry(f"760x{min(680,self.winfo_screenheight()-85)}")
        self.columnconfigure(1,weight=1)
        self.rowconfigure(9,weight=1)
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Escape>",lambda e:self.close())
        def txt(i,title,value="",fg=MUTED):
            label(self,page.theme,title,bg=WHITE).grid(row=i,column=0,sticky="nw",padx=14,pady=7)
            if value:
                lab=label(self,page.theme,value,bg=WHITE,fg=fg,wraplength=565)
                lab.grid(row=i,column=1,sticky="ew",padx=12,pady=4)
                return lab
        def box(i,title,values):
            txt(i,title)
            w=combobox(self,page.theme,values=values)
            w.grid(row=i,column=1,sticky="ew",padx=12,pady=3)
            w.current(0)
            return w
        self.people=(item.person,) if item else page.people
        self.person=box(0,"직원 · 사번",[p.title for p in self.people])
        if not item:
            self.person.set("직원을 선택하세요")
        actions=[EDIT,VOID] if old else ["퇴근 태그로 출근 보완" if self.evidence else "근무 기록 수동 등록"]
        if old and old.status=="OPEN":
            actions.append(MISSING)
        self.action=box(1,"처리 방식",actions)
        def interval(x,y):
            return (stamp(x) or "—")+"   ~   "+(stamp(y) or "—")
        txt(2,"RFID 원본",interval(ci,co))
        txt(3,"현재 기록",interval(old.check_in_at,old.check_out_at) if old else "등록 전")
        rest=txt(4,"현재 휴게",rest_text(old) if old else "—")
        if old and len(rest_text(old))>105:
            rest.configure(text=rest_text(old)[:98]+"…  (아래 구간 참조)")
        self.start=tk.StringVar(self,stamp(old.check_in_at) if old else ((item.day if item else page.today().isoformat())+" "))
        self.end=tk.StringVar(self,stamp(old.check_out_at if old else co))
        self.fields=[]
        for i,title,v in [(5,"출근 일시",self.start),(6,"퇴근 일시",self.end)]:
            txt(i,title)
            w=entry(self,page.theme,textvariable=v)
            w.grid(row=i,column=1,sticky="ew",padx=12,pady=3)
            self.fields.append(w)
        self.mode=box(7,"휴게 처리",([KEEP] if old else [])+[UNKNOWN,NONE,SPANS])
        txt(8,"구간 입력","예시  2027-01-04 12:00 ~ 2027-01-04 12:30   ·   한 줄에 한 구간")
        self.spans=tk.Text(self,height=3,font=page.theme.fonts["input"],width=35,bd=1,relief="solid")
        self.spans.grid(row=9,column=1,sticky="nsew",padx=12)
        if old:
            self.spans.insert("1.0","\n".join(interval(b.start_at,b.end_at) for b in old.breaks if b.start_at is not None))
        self.preview=txt(10,"변경 후"," ",BLUE)
        txt(11,"수정 사유 *")
        self.reason=entry(self,page.theme)
        self.reason.grid(row=11,column=1,sticky="ew",padx=12)
        self.error=txt(12,"안내"," ",DANGER)
        bar=tk.Frame(self,bg=WHITE)
        bar.grid(row=13,columnspan=2,sticky="ew",padx=12,pady=8)
        button(bar,"저장",self.save).pack(side="right")
        button(bar,"취소",self.close,variant="secondary").pack(side="right",padx=6)
        for var in (self.start,self.end):
            var.trace_add("write",self.update_preview)
        for w in (self.action,self.mode):
            w.bind("<<ComboboxSelected>>",self.update_preview)
        self.spans.bind("<KeyRelease>",self.update_preview)
        self.spans.bind("<<Paste>>",lambda event:self.after_idle(self.update_preview),add="+")
        self.update_preview()
        self.update_idletasks()
        self.grab_set()
        (self.fields[1] if old and old.check_out_at is None else self.fields[0]).focus_set()

    def values(self):
        return draft(self.start.get(),self.end.get(),self.mode.get(),self.spans.get("1.0","end"),self.old)

    def update_preview(self,*_):
        special=self.action.get() in (VOID,MISSING)
        for i,w in enumerate(self.fields):
            w.configure(state="readonly" if special or (i and self.evidence) else "normal")
        self.mode.configure(state="disabled" if special else "readonly")
        self.spans.configure(state="normal" if not special and self.mode.get()==SPANS else "disabled")
        try:
            text="원본 보존 · 시각과 휴게 입력값은 적용하지 않습니다." if special else self.values()[1]
        except CorrectionError as exc:
            text=str(exc)
        self.preview.configure(text=text)
        hint="날짜가 바뀌면 퇴근과 휴게에 익일 날짜를 입력하세요."
        if self.item and self.item.key.startswith("s:"):
            hint="퇴근 태그가 따로 있다면 해당 태그 행에서 보완하세요."
        if self.old and self.old.breaks and not special and self.mode.get() in (NONE,UNKNOWN):
            hint="기존 휴게 구간을 모두 제거합니다."
        self.error.configure(text=hint)

    def save(self):
        try:
            action=self.action.get()
            reason=AttendanceValidationPolicy.reason(self.reason.get())
            selected=self.person.current()
            if selected<0:
                raise CorrectionError("등록할 직원을 선택하세요.")
            person=self.people[selected]
            data={}
            if action in (VOID,MISSING):
                method="void" if action==VOID else "mark_missing_checkout"
                args=(self.old,)
            else:
                data,_=self.values()
                method="correct" if self.old else "create"
                args=(self.old or person.key,)
                if self.evidence:
                    method="complete_missing_checkin"
                    data.pop("end")
                    data["checkout_event_id"]=self.item.key[2:]
            if action==VOID:
                summary="기록을 무효 처리하고 집계에서 제외합니다. 원본 태그는 보존됩니다."
            elif action==MISSING:
                summary="진행 중인 근무를 검토 대상으로 바꿉니다. 이후 태그로 이 근무를 종료할 수 없습니다."
            else:
                summary=f"{self.start.get()} ~ {self.end.get() or '미퇴근'}"+chr(10)+self.values()[1]
                if self.old and self.old.breaks and self.mode.get() in (NONE,UNKNOWN):
                    summary+=chr(10)+"기존 휴게 구간을 모두 제거합니다."
            if not messagebox.askyesno("근태 변경 확인",f"{person.title} · {action}\n{summary}\n저장하시겠습니까?",parent=self):
                return
            if not self.winfo_exists():
                return
            self.page.run(lambda:getattr(self.page.service.edits,method)(*args,reason=reason,**data))
        except AuthError:
            self.close()
            return
        except CorrectionError as exc:
            self.error.configure(text=str(exc))
            return
        except Exception:
            if self.winfo_exists():
                self.error.configure(text="저장 결과를 확인할 수 없습니다. 다시 조회하세요.")
            return
        self.close()
        self.page.refresh("저장 완료")

    def close(self):
        self.page.dialog=None
        if self.winfo_exists():
            self.destroy()
