"""RFID 입력 결과: DB 및 UI에 독립적인 불변 객체."""
from dataclasses import dataclass
from typing import Literal

InputSource = Literal['HID', 'MANUAL_TEST']

@dataclass(frozen=True)
class RFIDInput:
    raw_uid: str
    normalized_uid: str | None
    tagged_at: int
    received_monotonic: float
    input_source: InputSource
    reason: str | None = None

    @property
    def is_valid(self) -> bool:
        return self.normalized_uid is not None and self.reason is None
