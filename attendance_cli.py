import sys
import sqlite3
import platform
import winsound


def main():
    """RFID 출퇴근 CLI 개발환경 확인."""

    print("=" * 50)
    print("RFID Attendance Management System")
    print("Version: 0.1.0")
    print("=" * 50)

    # 운영체제 확인
    print(f"OS: {platform.system()}")

    # Python 버전 확인
    print(f"Python: {platform.python_version()}")

    # Python 인터프리터 경로 확인
    print(f"Interpreter: {sys.executable}")

    # SQLite 엔진 버전 확인
    print(f"SQLite: {sqlite3.sqlite_version}")

    # 기존 스키마의 최소 SQLite 요구 버전 검사
    if sqlite3.sqlite_version_info < (3, 38, 0):
        raise RuntimeError("SQLite 3.38.0 이상이 필요합니다.")

    print("=" * 50)
    print("Environment check: SUCCESS")

    # 비프음 재생 테스트
    winsound.Beep(1500, 150)

    print("Sound test: COMPLETED")


if __name__ == "__main__":
    main()