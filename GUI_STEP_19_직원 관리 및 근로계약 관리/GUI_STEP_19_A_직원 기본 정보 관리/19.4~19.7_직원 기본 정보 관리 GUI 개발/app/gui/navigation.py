"""View routes, deliberately independent of Tkinter and the database."""
from dataclasses import dataclass


@dataclass(frozen=True)
class PageSpec:
    key: str
    title: str
    description: str
    section: str
    planned: tuple[str, ...] = ()


PAGES = (
    PageSpec("home", "홈", "지점별 근태 요약 및 업무 바로가기", "업무"),
    PageSpec("employees", "직원 관리", "직원 명부 및 인사 정보", "업무",
             ("직원 등록 및 정보 수정", "재직 상태 관리")),
    PageSpec("cards", "RFID 카드 관리", "카드 등록 및 직원 할당", "업무",
             ("카드 등록 및 상태 관리", "직원별 카드 할당 및 회수")),
    PageSpec("attendance", "출퇴근 기록", "출퇴근 이력 및 예외 기록", "업무",
             ("근무 기록 조회", "원본 RFID 이벤트 및 예외 기록 조회")),
    PageSpec("schedules", "근무 일정", "근무 시간 및 일정 관리", "업무",
             ("근로 조건 조회 및 수정", "근무 일정 관리")),
    PageSpec("attendance_review", "근태 관리", "누락·예외 기록 검토 및 근태 확정", "업무",
             ("출퇴근 누락 및 비정상 기록 검토", "기록 수정 및 근태 확정")),
    PageSpec("payroll_policy", "급여 정책", "최저시급 및 수당 지급 정책", "급여",
             ("최저시급 및 개근 인센티브 정책 관리", "주휴수당 및 인센티브 판정")),
    PageSpec("payroll", "급여 정산", "근무 기록 기반 급여 정산", "급여",
             ("급여 산정 내역 검토", "정산 확정 및 이력 조회")),
    PageSpec("audit", "감사 로그", "관리자 인증·계정 및 직원 변경 이력", "운영",
             ("관리자 인증·계정·직원 이력 조회", "업무 감사 로그는 단계별 확장")),
    PageSpec("system", "시스템 관리", "단말기 및 운영 환경 관리", "운영",
             ("지점 및 단말기 관리", "DB 및 시스템 상태 확인")),
)
PAGE_KEYS = tuple(page.key for page in PAGES)


class NavigationModel:
    def __init__(self, pages=PAGES, initial="home"):
        self.pages = tuple(pages)
        self._by_key = {page.key: page for page in self.pages}
        if len(self._by_key) != len(self.pages):
            raise ValueError("Duplicate page key")
        self._current = self.resolve(initial).key

    def resolve(self, key):
        """Unknown routes raise KeyError without changing navigation state."""
        return self._by_key[key]

    @property
    def current(self):
        return self.resolve(self._current)

    def select(self, key):
        target = self.resolve(key)
        changed = target.key != self._current
        self._current = target.key
        return changed
