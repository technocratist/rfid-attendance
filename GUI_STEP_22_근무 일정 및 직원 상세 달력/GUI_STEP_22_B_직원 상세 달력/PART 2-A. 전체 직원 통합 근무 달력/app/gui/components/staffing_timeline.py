"""Tk canvas timeline of exact civil-day segments; no business calculation."""
import tkinter as tk
from tkinter import ttk
from datetime import date
from app.gui.styles import WHITE, INK, MUTED, BORDER, BLUE, NOTE_INK
from app.gui.components import label
from app.gui.schedule_calendar_policy import KIND_COLORS, KIND_LABELS
from app.services.schedule_generation_policy import day_epoch

BREAK_COLOR="#D6DBE3"
UNCERTAIN="#E0B86A"
DUTY_COLOR="#469D78"
COUNT_COLOR="#345B90"


class StaffingTimeline(tk.Frame):
    """Two synchronized views in one scrollable canvas: staffing and staff shifts.

    The service has already clipped all intervals to the selected KST day.
    Draw precisely, never invent an untimed break interval.
    """
    def __init__(self,parent,theme):
        super().__init__(parent,bg=WHITE)
        self.theme=theme
        self._day=None
        self.columnconfigure(0,weight=1)
        self.rowconfigure(0,weight=1)
        self.canvas=tk.Canvas(self,bg=WHITE,highlightthickness=1,highlightbackground=BORDER,
                              height=242,width=360,bd=0)
        self.canvas.grid(row=0,column=0,sticky="nsew")
        v=ttk.Scrollbar(self,orient="vertical",command=self.canvas.yview,style="Admin.Vertical.TScrollbar")
        h=ttk.Scrollbar(self,orient="horizontal",command=self.canvas.xview,style="Admin.Horizontal.TScrollbar")
        v.grid(row=0,column=1,sticky="ns")
        h.grid(row=1,column=0,sticky="ew")
        self.canvas.configure(xscrollcommand=h.set,yscrollcommand=v.set)
        self.canvas.bind("<Configure>",self._draw,add="+")
        legend=tk.Frame(self,bg=WHITE)
        legend.grid(row=2,column=0,columnspan=2,sticky="ew",pady=(5,0))
        for i,(name,color) in enumerate((("정상",KIND_COLORS["NORMAL"]),("추가",KIND_COLORS["EXTRA"]),
                ("대타",KIND_COLORS["SUBSTITUTE"]),("휴게",BREAK_COLOR),("휴게 구간 미상",UNCERTAIN))):
            group=tk.Frame(legend,bg=WHITE)
            group.grid(row=i//3,column=i%3,sticky="w",padx=(0,7),pady=1)
            tk.Frame(group,width=12,height=12,bg=color).pack(side="left",padx=(0,3))
            label(group,theme,name,font="small",fg=MUTED,bg=WHITE).pack(side="left")
        self.info=label(self,theme,"",font="small",fg=MUTED,bg=WHITE,wraplength=430)
        self.info.grid(row=3,column=0,columnspan=2,sticky="ew",pady=(4,0))

    def set_day(self,daily):
        self._day=daily
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)
        self._draw()

    def clear(self):
        self.set_day(None)

    def _draw(self,event=None):
        c=self.canvas
        c.delete("all")
        day=self._day
        font=self.theme.fonts["small"]
        if day is None:
            self.info.configure(text="")
            c.configure(scrollregion=(0,0,max(1,c.winfo_width()),max(1,c.winfo_height())))
            return
        if not day.timeline_shifts:
            c.create_text(16,24,text="해당 날짜에 표시할 예정 근무가 없습니다.",fill=MUTED,
                          font=self.theme.fonts["body"],anchor="w")
            c.configure(scrollregion=(0,0,max(1,c.winfo_width()),max(1,c.winfo_height())))
            self.info.configure(text="KST 00:00~24:00 · 전일 이월 근무 포함")
            return
        left=120
        plot=max(650,c.winfo_width()-left-24)
        width=left+plot+24
        start=day_epoch(date.fromisoformat(day.work_date))
        def x(epoch):
            return left+(epoch-start)*plot/86400
        top=22; graph_bottom=91; row_top=118; row_h=30
        height=max(242,row_top+row_h*len(day.timeline_shifts)+12)
        for hour in range(0,25,2):
            px=left+plot*hour/24
            c.create_text(px,10,text=f"{hour:02d}:00",font=font,fill=MUTED)
            c.create_line(px,top,px,height-6,fill="#E7EBF1")
        max_count=max(1,max(b.scheduled_count for b in day.timeline))
        def y(n):
            return graph_bottom-(graph_bottom-top)*n/max_count
        c.create_text(5,top+5,text=f"인원 (최대 {max_count})",font=font,fill=INK,anchor="w")
        c.create_text(5,graph_bottom-1,text="0명",font=font,fill=MUTED,anchor="w")
        c.create_line(left,graph_bottom,left+plot,graph_bottom,fill=BORDER)
        for b in day.timeline:
            a,z=x(b.start_at),x(b.end_at)
            if b.on_duty_min_count:
                c.create_rectangle(a,y(b.on_duty_min_count),z,graph_bottom,fill=DUTY_COLOR,outline="")
            if b.on_duty_max_count>b.on_duty_min_count:
                c.create_rectangle(a,y(b.on_duty_max_count),z,y(b.on_duty_min_count),
                                   fill=UNCERTAIN,outline="",stipple="gray50")
            c.create_line(a,y(b.scheduled_count),z,y(b.scheduled_count),fill=COUNT_COLOR,width=2)
            if b.scheduled_count and z-a>=28:
                value=(str(b.on_duty_min_count) if b.on_duty_min_count==b.on_duty_max_count else
                       f"{b.on_duty_min_count}~{b.on_duty_max_count}")
                c.create_text((a+z)/2,max(top+5,y(b.on_duty_max_count)-6),text=value,
                              font=font,fill=INK)
        c.create_line(0,106,width,106,fill=BORDER)
        for i,view in enumerate(day.timeline_shifts):
            shift=view.shift
            yy=row_top+i*row_h
            text=view.employee.name
            if len(text)>10:text=text[:9]+"…"
            subtitle=KIND_LABELS[shift.kind]+(" · 전일" if shift.work_date!=day.work_date else "")
            c.create_text(5,yy+5,text=text,font=font,fill=INK,anchor="w")
            c.create_text(5,yy+17,text=subtitle,font=font,fill=MUTED,anchor="w")
            for seg in view.segments:
                a,z=x(seg.start_at),x(seg.end_at)
                c.create_rectangle(a,yy,z,yy+20,fill=KIND_COLORS[shift.kind],outline="")
                if shift.planned_break_seconds and shift.break_start_at is None:
                    c.create_rectangle(a,yy,z,yy+20,fill=UNCERTAIN,outline="",stipple="gray25")
            for b in view.breaks:
                c.create_rectangle(x(b.start_at),yy,x(b.end_at),yy+20,fill=BREAK_COLOR,outline="")
            c.create_line(0,yy+row_h-3,width,yy+row_h-3,fill="#F1F3F6")
        c.configure(scrollregion=(0,0,width,height))
        self.info.configure(text="KST 00:00~24:00 · 파란 선: 예정 인원 · 녹색: 휴게 제외 근무 인원 · 노란 범위: 휴게 구간 미상으로 인원 범위 표시")
