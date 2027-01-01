"""One source of interval and break arithmetic for preview and the existing calendar."""
from app.models.employee import WORKPLACES
from app.models.substitution import SubstitutionInput, SubstitutionCoverage
from app.models.work_schedule import WorkScheduleConflict, WorkScheduleValidationError
from app.repositories.calendar_query_repository import ActiveLink
from app.services.calendar_statistics import shift_views
from app.services.schedule_editor_service import shift_input
from app.services.schedule_generation_policy import day_epoch, parse_day

REASONS = {"PERSONAL":"개인 사정", "ILLNESS":"질병", "LEAVE":"휴가",
           "SHORTAGE":"인력 부족", "OTHER":"기타"}


class SubstitutionPolicy:
    @staticmethod
    def reason(text, *, required=True, limit=300):
        if (not isinstance(text, str) or len(text) > limit or not text.isprintable()
                or (required and not text.strip())):
            raise WorkScheduleValidationError(f"사유는 한 줄로 {limit}자 이내로 입력하세요.")
        return text.strip()

    @classmethod
    def validate(cls, original, command):
        if not isinstance(command, SubstitutionInput) or not all(isinstance(v,str) for v in (
                command.employee_id,command.workplace_code,command.reason_code,command.start,
                command.end,command.pause,command.resume)):
            raise WorkScheduleValidationError("대타 입력 형식이 잘못되었습니다.")
        if command.employee_id == original.employee_id:
            raise WorkScheduleValidationError("본인을 대타로 지정할 수 없습니다.")
        if command.workplace_code not in WORKPLACES or command.reason_code not in REASONS:
            raise WorkScheduleValidationError("근무지와 사유 분류를 선택하세요.")
        cls.reason(command.detail, required=command.reason_code=="OTHER", limit=500)
        if bool(command.start) != bool(command.end) or bool(command.pause) != bool(command.resume):
            raise WorkScheduleValidationError("시작과 종료 시각을 함께 입력하세요.")

    @staticmethod
    def schedule(original, command, term_id):
        day = original.work_date if command.work_date is None else command.work_date
        start, end = command.start, command.end
        if not start:
            epoch = day_epoch(parse_day(original.work_date))
            def clock(t):
                h, m = divmod((t-epoch)//60, 60)
                return f"{h%24:02d}:{m:02d}"
            if original.start_at%60 or original.end_at%60:
                raise WorkScheduleValidationError("초 단위 일정은 대체 구간을 직접 지정하세요.")
            start, end = clock(original.start_at), clock(original.end_at)
        return shift_input(day,term_id,start,end,command.pause,command.resume,kind="EXTRA")

    @staticmethod
    def coverage(original, intervals):
        ordered = sorted(intervals, key=lambda item: item.start_at)
        links = []
        last = original.start_at
        net = 0
        for i, row in enumerate(ordered):
            if not original.start_at <= row.start_at < row.end_at <= original.end_at:
                raise WorkScheduleValidationError("대타 구간이 원래 근무시간을 벗어납니다.")
            if row.start_at < last:
                raise WorkScheduleConflict("이미 배정된 대타 구간과 겹칩니다.")
            last = row.end_at
            net += row.end_at - row.start_at - row.planned_break_seconds
            links.append(ActiveLink(str(i),original.schedule_id,f"{original.schedule_id}:part:{i}",row.start_at,row.end_at))
        view, = shift_views((original,), links)
        mode = "NONE" if not links else ("PARTIAL" if view.segments else "FULL")
        return SubstitutionCoverage(mode,view.segments,view.breaks,view.net_seconds,net)
