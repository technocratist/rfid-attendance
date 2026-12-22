"""Canvas button with visible hover/pressed/selected/busy and keyboard focus."""
import tkinter as tk
from dataclasses import dataclass


@dataclass(frozen=True)
class ButtonPalette:
    normal: str
    hover: str
    pressed: str
    selected: str
    outline: str


CHECK_IN_PALETTE = ButtonPalette("#15803d", "#166534", "#14532d", "#14532d", "#4ade80")
CHECK_OUT_PALETTE = ButtonPalette("#2563eb", "#1d4ed8", "#1e3a8a", "#1e3a8a", "#93c5fd")


def rounded_points(x0, y0, x1, y1, radius):
    """Control points for a rounded Tk polygon, clamped to its bounding box."""
    r = max(0, min(radius, (x1-x0)/2, (y1-y0)/2))
    return (x0+r,y0, x0+r,y0, x1-r,y0, x1-r,y0, x1,y0, x1,y0+r,
            x1,y0+r, x1,y1-r, x1,y1-r, x1,y1, x1-r,y1, x1-r,y1,
            x0+r,y1, x0+r,y1, x0,y1, x0,y1-r, x0,y1-r,
            x0,y0+r, x0,y0+r, x0,y0, x0+r,y0)


class RoundedButton(tk.Canvas):
    def __init__(self, master, *, label, command, palette, font, hint_font, bg):
        super().__init__(master, bg=bg, borderwidth=0, highlightthickness=0,
                         width=1, height=1, cursor="hand2", takefocus=True)
        self.label, self.command, self.palette = label, command, palette
        self.title_font, self.hint_font = font, hint_font
        self.selected = self.processing = self.hover = self.pressed = self.focused = False
        self.enabled = True
        self._key_down = False
        self.bind("<Configure>", self._redraw)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<FocusIn>", self._focus_in)
        self.bind("<FocusOut>", self._focus_out)
        # Space is an accessible deliberate selection. Do not bind Return:
        # future HID readers send digits followed by Enter.
        self.bind("<KeyPress-space>", self._space_press)
        self.bind("<KeyRelease-space>", self._space_release)

    def set_visual(self, *, selected=False, enabled=True, processing=False):
        self.selected, self.enabled, self.processing = selected, enabled, processing
        if not enabled:
            self.pressed = self._key_down = False
        self.configure(cursor="hand2" if enabled else "arrow", takefocus=enabled)
        self._redraw()

    def invoke(self):
        if self.enabled:
            return self.command()
        return None

    def _enter(self, _event):
        self.hover = True
        self._redraw()

    def _leave(self, _event):
        self.hover = False
        self._redraw()

    def _press(self, _event):
        if self.enabled:
            self.focus_set()
            self.pressed = True
            self._redraw()
        return "break"

    def _release(self, event):
        pressed = self.pressed
        self.pressed = False
        self._redraw()
        if pressed and self.enabled and 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.invoke()
        return "break"

    def _focus_in(self, _event):
        self.focused = True
        self._redraw()

    def _focus_out(self, _event):
        self.focused = self.pressed = self._key_down = False
        self._redraw()

    def _space_press(self, _event):
        if self.enabled and not self._key_down:
            self._key_down = self.pressed = True
            self._redraw()
        return "break"

    def _space_release(self, _event):
        pressed = self._key_down
        self._key_down = self.pressed = False
        self._redraw()
        if pressed:
            self.invoke()
        return "break"

    def _redraw(self, _event=None):
        self.delete("all")
        w,h = self.winfo_width(), self.winfo_height()
        if w < 18 or h < 18:
            return
        p = self.palette
        if self.processing:
            fill = p.selected
        elif not self.enabled:
            fill = "#64748b"
        elif self.pressed and (self.hover or self._key_down):
            fill = p.pressed
        elif self.selected:
            fill = p.selected
        elif self.hover:
            fill = p.hover
        else:
            fill = p.normal
        outline = p.outline if self.selected or self.processing else ("#334155" if self.focused else fill)
        thickness = 4 if self.selected or self.processing else 2
        offset = 3 if self.pressed else 0
        self.create_polygon(rounded_points(5, 7, w-5, h-2, 22), smooth=True,
                            splinesteps=32, fill="#cbd5e1", outline="")
        self.create_polygon(rounded_points(4, 4+offset, w-4, h-7+offset, 22),
                            smooth=True, splinesteps=32, fill=fill,
                            outline=outline, width=thickness)
        hint = "처리 중" if self.processing else ("카드를 태그해주세요" if self.selected else "")
        # Font sizes are computed by the parent. Center title and hint together.
        title_height = self.title_font.metrics("linespace")
        hint_height = self.hint_font.metrics("linespace") if hint else 0
        gap = 5 if hint else 0
        total = title_height + hint_height + gap
        y = (h-total)/2 + offset
        self.create_text(w/2, y+title_height/2, text=self.label, font=self.title_font,
                         fill="#ffffff", tags=("title",))
        if hint:
            self.create_text(w/2, y+title_height+gap+hint_height/2, text=hint,
                             font=self.hint_font, fill="#ffffff", tags=("hint",))
