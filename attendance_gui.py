"""Employee attendance screen entry point (STEP 16.3.2 UI preview only)."""
import argparse
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(description="RFID 직원용 GUI (화면 테스트 · DB/RFID 미연동)")
    parser.parse_args(argv)

    # --help and importing this module do not require Tkinter or a display.
    try:
        import tkinter as tk
        from app.employee_gui.main_window import EmployeeAttendanceWindow
    except ImportError:
        print("Tkinter is unavailable. Check Python's Tcl/Tk installation.", file=sys.stderr)
        return 1

    try:
        root = tk.Tk()
    except tk.TclError:
        print("Cannot open a graphical display. Run in a desktop session.", file=sys.stderr)
        return 1
    try:
        EmployeeAttendanceWindow(root)
        root.mainloop()
    finally:
        try:
            if root.winfo_exists():
                root.destroy()
        except tk.TclError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
