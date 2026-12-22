"""Read-only local clock and Windows Time Service diagnostic."""
import locale
import subprocess
import sys
from datetime import datetime, timezone
from app.infrastructure.system_clock import capture_clock, local_datetime


def main():
    wall, mono = capture_clock()
    print(f"UTC: {datetime.fromtimestamp(wall, timezone.utc).isoformat()}")
    print(f"KST: {local_datetime(wall).isoformat()}")
    print(f"Unix seconds: {wall}; monotonic seconds: {mono:.3f}")
    print("Clock quality: LOCAL (external time not independently verified)")
    if sys.platform != 'win32':
        print("Windows Time Service diagnostic is available only on Windows.")
        return 0
    try:
        result = subprocess.run(
            ['w32tm.exe', '/query', '/status'], capture_output=True,
            timeout=10, text=True, encoding=locale.getpreferredencoding(False),
            errors='replace', check=False,
        )
        print(result.stdout, end='')
        if result.stderr:
            print(result.stderr, file=sys.stderr, end='')
        if result.returncode:
            print("Could not query Windows Time Service; inspect Windows settings.")
            return 1
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"Time Service query failed: {exc}", file=sys.stderr)
        return 1
    print("Inspect synchronization source and last successful sync manually.")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
