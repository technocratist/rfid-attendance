"""Admin-only ttk style registration, independently testable without a Tk root."""
from app.gui import styles as c


def register_admin_styles(style, fonts):
    """Apply namespaced styles to an already selected ttk theme.

    ttk selects the first matching state rule; disabled precedes pressed,
    hover, invalid, and focus so inactive controls never look actionable.
    """
    def button(name, background, foreground, hover, *, pad, font="nav_bold",
               pressed=None, anchor="center", border=None, focus=None):
        edge = border or background
        style.configure(name, background=background, foreground=foreground,
                        font=fonts[font], anchor=anchor, padding=pad,
                        borderwidth=1 if border else 0, relief="flat",
                        focuscolor=focus or foreground, focusthickness=2,
                        lightcolor=edge, darkcolor=edge, bordercolor=edge)
        style.map(name,
                  background=[("disabled", c.DISABLED_BG), ("pressed", pressed or hover),
                              ("active", hover)],
                  foreground=[("disabled", c.DISABLED_INK)],
                  bordercolor=[("disabled", c.BORDER), ("focus", focus or foreground)])

    # Keep the STEP 17.2/17.3 names, fonts and spacing intact.
    button("Admin.Nav.TButton", c.NAV, c.NAV_TEXT, c.NAV_HOVER,
           pad=(14, 9), font="nav", anchor="w", focus="#7EA9FF")
    style.map("Admin.Nav.TButton", foreground=[("disabled", c.DISABLED_INK), ("active", c.WHITE)])
    button("Admin.Selected.TButton", c.BLUE, c.WHITE, c.BLUE_DARK,
           pad=(14, 9), anchor="w", focus=c.WHITE)
    button("Admin.Primary.TButton", c.BLUE, c.WHITE, c.BLUE_DARK, pad=(16, 9))
    button("Admin.Secondary.TButton", c.WHITE, c.BLUE_DARK, c.BLUE_LIGHT,
           pad=(12, 9), border=c.BORDER, focus=c.FOCUS)
    button("Admin.Danger.TButton", c.DANGER, c.WHITE, c.DANGER_DARK, pad=(16, 9))
    button("Admin.Tile.TButton", c.WHITE, c.BLUE_DARK, c.BLUE_LIGHT,
           pad=(0, 4), font="card", anchor="w", focus=c.FOCUS)

    # Two text lines (weekday + selection mark); target 150% of the former
    # button height using actual font metrics for the current Tk DPI/font.
    former_height = 2 * fonts["body"].metrics("linespace") + 2 * 9 + 2
    target_height = (3 * former_height + 1) // 2
    weekday_lines = 2 * fonts["weekday"].metrics("linespace")
    weekday_pad = (2, max(12, (target_height - weekday_lines - 2 + 1) // 2))
    button("Admin.WeekdayOff.TButton", "#F1F3F6", c.INK, c.BLUE_LIGHT,
           pad=weekday_pad, font="weekday", border=c.BORDER, focus=c.FOCUS)
    button("Admin.WeekdayOn.TButton", c.BLUE, c.WHITE, c.BLUE_DARK,
           pad=weekday_pad, font="weekday", border=c.BLUE, focus=c.WHITE)

    # Explicit styles for editable, readonly, invalid and disabled inputs.
    field_maps = {
        "fieldbackground": [("disabled", c.DISABLED_BG), ("invalid", c.DANGER_LIGHT),
                            ("readonly", c.READONLY_BG)],
        "foreground": [("disabled", c.DISABLED_INK)],
        "bordercolor": [("disabled", c.BORDER), ("invalid", c.DANGER), ("focus", c.FOCUS)],
        "lightcolor": [("disabled", c.BORDER), ("invalid", c.DANGER), ("focus", c.FOCUS)],
        "darkcolor": [("disabled", c.BORDER), ("invalid", c.DANGER), ("focus", c.FOCUS)],
    }
    for name in ("Admin.Entry.TEntry", "Admin.Password.TEntry", "Admin.TCombobox"):
        style.configure(name, font=fonts["input"], padding=(10, 8),
                        fieldbackground=c.WHITE, foreground=c.INK, background=c.WHITE,
                        bordercolor=c.BORDER, lightcolor=c.BORDER, darkcolor=c.BORDER,
                        borderwidth=1, insertcolor=c.INK, selectbackground=c.BLUE,
                        selectforeground=c.WHITE)
        style.map(name, **field_maps)
    style.configure("Admin.TCombobox", arrowcolor=c.MUTED, arrowsize=14)
    style.map("Admin.TCombobox", arrowcolor=[("disabled", c.DISABLED_INK),
                                            ("active", c.BLUE_DARK)])
    for name, background in (("Admin.TCheckbutton", c.WHITE),
                             ("Admin.Page.TCheckbutton", c.BG)):
        style.configure(name, font=fonts["body"], padding=(0, 4),
                        background=background, foreground=c.INK,
                        indicatorbackground=c.WHITE, indicatorforeground=c.BLUE,
                        indicatorcolor=c.WHITE, bordercolor=c.BORDER,
                        focuscolor=c.FOCUS, focusthickness=2)
        style.map(name,
                  foreground=[("disabled", c.DISABLED_INK)],
                  background=[("active", c.BLUE_LIGHT)],
                  indicatorcolor=[("disabled", c.DISABLED_BG), ("selected", c.BLUE)],
                  indicatorbackground=[("disabled", c.DISABLED_BG)])

    # Row height follows actual font line spacing (including Tk scaling).
    rowheight = max(30, int(fonts["table"].metrics("linespace")) + 12)
    style.configure("Admin.Treeview", font=fonts["table"], background=c.WHITE,
                    fieldbackground=c.WHITE, foreground=c.INK, rowheight=rowheight,
                    borderwidth=1, bordercolor=c.BORDER, relief="flat")
    style.map("Admin.Treeview", background=[("selected", c.BLUE)],
              foreground=[("selected", c.WHITE)])
    style.configure("Admin.Treeview.Heading", font=fonts["table_heading"],
                    background=c.TABLE_HEADER, foreground=c.INK, relief="flat",
                    padding=(10, 8), bordercolor=c.BORDER, borderwidth=1,
                    lightcolor=c.BORDER, darkcolor=c.BORDER)
    style.map("Admin.Treeview.Heading",
              background=[("pressed", c.BLUE_LIGHT), ("active", c.BLUE_LIGHT)])

    style.configure("Admin.Surface.TFrame", background=c.WHITE)
    for orientation in ("Vertical", "Horizontal"):
        name = f"Admin.{orientation}.TScrollbar"
        style.configure(name, background=c.BORDER, troughcolor=c.READONLY_BG,
                        arrowcolor=c.MUTED, bordercolor=c.BORDER,
                        lightcolor=c.BORDER, darkcolor=c.BORDER, width=13, arrowsize=11)
        style.map(name, background=[("active", c.NAV_MUTED), ("pressed", c.NAV_MUTED)])
    style.configure("Admin.Sidebar.Vertical.TScrollbar", background=c.NAV_HOVER,
                    troughcolor=c.NAV, bordercolor=c.NAV, arrowcolor=c.NAV_MUTED,
                    lightcolor=c.NAV, darkcolor=c.NAV, width=10, arrowsize=9)
