"""Best-effort Windows audio. Audio failure never changes a committed result."""
import time

PATTERNS = {
    'CHECK_IN': ((1000,150),), 'CHECK_OUT': ((800,120),(800,120)),
    'DUPLICATE': ((500,80),), 'UNREGISTERED': ((350,400),),
    'INACTIVE': ((350,200),(350,200)), 'REVIEW': ((600,150),(400,150)),
    'INVALID': ((350,400),), 'ERROR': ((300,200),)*3,
}

def play_sound(outcome, *, enabled=True, beep=None, sleep=time.sleep):
    if not enabled:
        return True
    try:
        if beep is None:
            import winsound
            beep = winsound.Beep
        for i, (frequency, duration) in enumerate(PATTERNS.get(outcome, PATTERNS['ERROR'])):
            if i:
                sleep(0.08)
            beep(frequency, duration)
        return True
    except (ImportError, OSError, RuntimeError, ValueError):
        return False
