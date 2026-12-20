"""STEP 02: USB HID RFID 리더기 단독 입력 테스트."""

from datetime import datetime
import string
import time


def detect_format(raw_uid: str) -> str:
    """입력 문자열의 문자 구성을 분류한다(실제 UID 인코딩은 확정하지 않음)."""
    if raw_uid.isascii() and raw_uid.isdecimal():
        return "숫자(ASCII)만 포함 - 10진수 출력 후보"

    if raw_uid and all(char in string.hexdigits for char in raw_uid):
        return "16진수 문자만 포함 - 16진수 출력 후보"

    return "기타 문자 포함 - 리더기 출력 설정 확인"


def main() -> None:
    """RFID 리더기의 키보드 입력을 한 줄씩 확인한다."""
    print("=" * 58)
    print("RFID Reader Input Test")
    print("USB HID Keyboard Mode | DB 미연결")
    print("카드를 태그하세요. 자동 Enter가 없으면 직접 누르세요.")
    print("종료: Ctrl+C (또는 Windows에서 Ctrl+Z 후 Enter)")
    print("=" * 58)

    count = 0
    previous_uid = None
    previous_time = None

    try:
        while True:
            # USB HID 리더기가 키보드처럼 입력한 문자를 받는다.
            # input()은 줄 끝의 개행을 제거하고 문자열을 반환한다.
            # UID의 앞자리 0과 공백을 보존하기 위해 int()나 strip()을
            # 사용하지 않는다.
            raw_uid = input("\n태그 대기 > ")

            # Enter만 들어온 경우 정상 태그 건수에 포함하지 않는다.
            if raw_uid == "":
                print("[안내] 빈 입력입니다.")
                continue

            # 입력 완료 시점의 로컬 시각 및 단조 증가 시계값을 기록한다.
            received_at = datetime.now().astimezone()
            received_time = time.monotonic()

            count += 1

            print(f"인식 번호 : {count}")