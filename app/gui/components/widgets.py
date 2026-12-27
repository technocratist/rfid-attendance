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


BUTTON_STYLES = {
    "primary": "Admin.Primary.TButton",
    "secondary": "Admin.Secondary.TButton",
    "danger": "Admin.Danger.TButton",
    "tile": "Admin.Tile.TButton",
    "nav": "Admin.Nav.TButton",
    "selected": "Admin.Selected.TButton",
}


def button(parent, text, command=None, *, variant="primary", **kwargs):
    """Create a common ttk button; geometry remains the caller's choice."""
    from tkinter import ttk
    if variant not in BUTTON_STYLES:
        raise ValueError(f"Unknown button variant: {variant}")
    kwargs.setdefault("takefocus", True)
    return ttk.Button(parent, text=text, command=command, style=BUTTON_STYLES[variant], **kwargs)


def entry(parent, theme, *, password=False, **kwargs):
    """Common input; password masking is only presentation, not storage."""
    from tkinter import ttk
    kwargs.setdefault("font", theme.fonts["input"])
    kwargs.setdefault("takefocus", True)
    if password:
        kwargs.setdefault("show", "•")
    return ttk.Entry(parent, style="Admin.Password.TEntry" if password else "Admin.Entry.TEntry",
                     **kwargs)


def combobox(parent, theme, *, values=(), state="readonly", **kwargs):
    """Readonly by default. Pass state='normal' for editable selections."""
    from tkinter import ttk
    kwargs.setdefault("font", theme.fonts["input"])
    kwargs.setdefault("takefocus", True)
    return ttk.Combobox(parent, values=tuple(values), state=state, style="Admin.TCombobox", **kwargs)


def checkbutton(parent, text, *, surface="panel", **kwargs):
    """Checkbutton with matching panel or page background."""
    from tkinter import ttk
    styles = {"panel": "Admin.TCheckbutton", "page": "Admin.Page.TCheckbutton"}
    if surface not in styles:
        raise ValueError(f"Unknown checkbutton surface: {surface}")
    kwargs.setdefault("takefocus", True)
    return ttk.Checkbutton(parent, text=text, style=styles[surface], **kwargs)


def set_invalid(widget, invalid=True):
    """Mark an input invalid without changing readonly/disabled states."""
    widget.state(["invalid" if invalid else "!invalid"])
