"""Isolated structure preview: no authentication, database or business views."""
import tkinter as tk
from tkinter import ttk

from app.gui.navigation import PAGES


class StructurePreview(ttk.Frame):
    def __init__(self, root):
        super().__init__(root, padding=24)
        root.title("RFID 관리자 GUI | STEP 17.1 구조 확인")
        root.minsize(460, 370)
        root.geometry("540x440")
        self.pack(fill="both", expand=True)
        ttk.Label(self, text="관리자 GUI 프로젝트 구조",
                  font=("TkDefaultFont", 16, "bold")).pack(anchor="w", pady=(0, 10))
        ttk.Label(self, text="미리보기 전용 · 실제 DB에 연결하지 않습니다.",
                  wraplength=400).pack(anchor="w", pady=(0, 12))
        modules = ttk.LabelFrame(self, text="등록된 화면 경로", padding=12)
        modules.pack(fill="both", expand=True)
        for i, spec in enumerate(PAGES):
            ttk.Label(modules, text=spec.title).grid(row=i, column=0, sticky="w", padx=(0, 24), pady=2)
            ttk.Label(modules, text=spec.key).grid(row=i, column=1, sticky="w", pady=2)
        ttk.Button(self, text="닫기", command=root.destroy).pack(anchor="e", pady=(12, 0))
