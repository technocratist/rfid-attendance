"""Pure session rules; no database or hardware dependencies."""
def session_review_reason(status, elapsed, maximum):
    if elapsed < 0:
        return 'CLOCK_REVERSED'
    if status != 'OPEN' or elapsed == 0 or elapsed > maximum:
        return 'SESSION_REQUIRES_REVIEW'
    return None
