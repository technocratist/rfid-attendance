"""포커스가 있는 콘솔에서 한 줄씩 UID를 수신한다."""
from collections.abc import Callable, Iterator
from app.models.rfid_input import RFIDInput, InputSource
from app.infrastructure.rfid_reader import parse_rfid_input


def read_rfid_input(*, input_source: InputSource, reader: Callable[[str], str] = input) -> RFIDInput:
    """Enter 수신 후 공통 파서 호출. EOF/Ctrl+C는 호출자에게 전달."""
    return parse_rfid_input(reader('태그 대기 > '), input_source=input_source)


def iter_rfid_inputs(*, input_source: InputSource, reader: Callable[[str], str] = input) -> Iterator[RFIDInput]:
    """EOF 또는 Ctrl+C에서 정상 종료. 빈 입력도 INVALID 후보로 반환."""
    while True:
        try:
            yield read_rfid_input(input_source=input_source, reader=reader)
        except (EOFError, KeyboardInterrupt):
            return
