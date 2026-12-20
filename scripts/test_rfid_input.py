"""프로젝트 루트에서 python -m scripts.test_rfid_input 실행. DB 변경 없음."""
import argparse
from app.cli.input_handler import iter_rfid_inputs


def main():
    parser = argparse.ArgumentParser(description='STEP 06 RFID 입력 테스트')
    parser.add_argument('--hid', action='store_true', help='실물 리더기 입력 모드')
    args = parser.parse_args()
    source = 'HID' if args.hid else 'MANUAL_TEST'
    print(f'RFID input test | {source} | DB 미연결 | Ctrl+C 종료')
    for event in iter_rfid_inputs(input_source=source):
        print(f'raw={event.raw_uid!r}, uid={event.normalized_uid!r}, '
              f'valid={event.is_valid}, tagged_at={event.tagged_at}, '
              f'monotonic={event.received_monotonic:.6f}, reason={event.reason}')
    print('\n종료')


if __name__ == '__main__':
    main()
