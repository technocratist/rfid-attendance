"""Screen-aware geometry policy; independent of Tk and the database."""
from dataclasses import dataclass

DEFAULT_WIDTH = 1180
DEFAULT_HEIGHT = 700
MIN_WIDTH = 920
MIN_HEIGHT = 600
HORIZONTAL_RESERVE = 48
VERTICAL_RESERVE = 96


@dataclass(frozen=True)
class WindowBounds:
    width: int
    height: int
    min_width: int
    min_height: int
    x: int
    y: int

    @property
    def geometry(self):
        return f"{self.width}x{self.height}+{self.x}+{self.y}"


def choose_window_bounds(screen_width, screen_height, *, requested_width=0, requested_height=0):
    """Choose an initial size and a *bounded* minimum for the current screen.

    Reserved pixels leave space for window decorations and the OS taskbar.
    The actual work area is OS-dependent; this is a conservative sizing policy,
    not a native multi-monitor work-area lookup.
    """
    screen_width = max(1, int(screen_width))
    screen_height = max(1, int(screen_height))
    max_width = max(1, screen_width - HORIZONTAL_RESERVE)
    max_height = max(1, screen_height - VERTICAL_RESERVE)
    min_width = min(max_width, max(MIN_WIDTH, int(requested_width)))
    min_height = min(max_height, max(MIN_HEIGHT, int(requested_height)))
    width = min(max_width, max(DEFAULT_WIDTH, min_width))
    height = min(max_height, max(DEFAULT_HEIGHT, min_height))
    return WindowBounds(width, height, min_width, min_height,
                        max(0, (screen_width - width) // 2),
                        max(0, (screen_height - height - 32) // 2))
