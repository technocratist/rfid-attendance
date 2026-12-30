"""Administrator GUI palette (shared; no Tk dependency)."""
BG = "#F3F6FA"
WHITE = "#FFFFFF"
INK = "#18283D"
MUTED = "#52647A"
BORDER = "#DCE3ED"
NAV = "#17263C"
NAV_TEXT = "#DDE6F2"
NAV_MUTED = "#A6B5C9"
NAV_HOVER = "#2A3D57"
BLUE = "#235CC8"
BLUE_DARK = "#19499F"
BLUE_LIGHT = "#EAF1FF"
NOTE = "#FFF5DB"
NOTE_INK = "#76500A"

# Semantic states for common admin widgets.
DANGER = "#B4232B"
DANGER_DARK = "#8D1720"
DANGER_LIGHT = "#FFF1F2"
FOCUS = "#356ED3"
DISABLED_BG = "#E8EDF3"
DISABLED_INK = "#718096"
READONLY_BG = "#F1F4F8"
ROW_ALT = "#F5F8FC"
TABLE_HEADER = "#E8EEF6"
SUCCESS = "#167447"

# Shared spacing in logical Tk pixels; fonts use points (native Tk scaling).
SPACE_XS = 4
SPACE_SM = 8
SPACE_MD = 12
SPACE_LG = 16
SPACE_XL = 24

FONT_SPECS = (
    ("small", 9, "normal"), ("body", 10, "normal"),
    ("nav", 10, "normal"), ("nav_bold", 10, "bold"),
    ("section", 11, "bold"), ("brand", 15, "bold"),
    ("title", 23, "bold"), ("card", 14, "bold"),
    ("input", 10, "normal"), ("table", 10, "normal"),
    ("table_heading", 10, "bold"),
    ("weekday", 14, "normal"),
)
