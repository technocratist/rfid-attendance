"""Common Tk widget helpers; extended in STEP 17.4."""
from app.gui.styles import BG, WHITE, INK, BORDER


def label(parent, theme, text="", *, font="body", fg=INK, bg=BG, **kwargs):
    """Consistent labels with explicit background/foreground, no global defaults."""
    import tkinter as tk
    return tk.Label(parent, text=text, font=theme.fonts[font], fg=fg, bg=bg,
                    anchor="w", justify="left", **kwargs)


def panel(parent, *, bg=WHITE, border=BORDER):
    import tkinter as tk
    return tk.Frame(parent, bg=bg, highlightthickness=1, highlightbackground=border,
                    highlightcolor=border, bd=0)
