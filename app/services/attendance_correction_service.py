"""Administrative corrections only. No synthetic events, payroll or absence decisions."""
from contextlib import contextmanager
import sqlite3
import time
from uuid import uuid4

from app.database.schema_versions import schema_version
from app.infrastructure.system_clock import local_datetime
from app.models.audit import AuditActor
from app.models.auth import ADMIN, SUPER_ADMIN, SessionRequired
from app.repositories.attendance_correction_repository import AttendanceCorrectionRepository, Record
from app.services.admin_session_access import AdminSessionAccess
from app.services.audit_service import AuditService


class CorrectionError(Exception):
    pass


class CorrectionConflict(CorrectionError):
    pass


class AttendanceValidationPolicy:
    @staticmethod
    def reason(value):
        if not isinstance(value,str) or not 1<=len(value.strip())<=500 or "\x00" in value:
            raise CorrectionError("수정 사유를 1~500자로 입력하세요.")
        return value.strip()

    @staticmethod
    def day(t,now):
        if type(t) is not int or not 0<=t<=now:
            raise CorrectionError("시각은 현재까지의 Unix 초 단위 정수로 입력하세요.")
        return local_datetime(t).date().isoformat()

    @staticmethod
    def breaks(spans,start,end):
        if not isinstance(spans,(list,tuple)) or end is None:
            raise CorrectionError("퇴근 기록과 휴게 구간을 확인하세요.")
        result=[]
        for pair in spans:
            if (not isinstance(pair,(tuple,list)) or len(pair)!=2 or
                    any(type(v) is not int for v in pair) or not start<=pair[0]<pair[1]<=end):
                raise CorrectionError("휴게 구간은 근무시간 안에 있어야 합니다.")
            result.append(tuple(pair))
        result.sort()
        if any(a[1]>b[0] for a,b in zip(result,result[1:])):
            raise CorrectionError("휴게시간이 겹칩니다.")
        return result


class AttendanceLockPolicy:
    @staticmethod
    def check(conn,employee,first,last,old):
        if old:
            if old.confirmed_at is not None or old.status=="VOID":
                raise CorrectionConflict("확정 또는 무효 처리된 기록입니다.")
            if conn.execute("SELECT 1 FROM attendance_allocations WHERE record_id=?",
                            (old.record_id,)).fetchone():
                raise CorrectionConflict("근무 실적 배분을 먼저 해제하세요.")
        if conn.execute("""SELECT 1 FROM v_attendance_locks WHERE employee_id=?
            AND first_day<=? AND last_day>=? LIMIT 1""",(employee,last,first)).fetchone():
            raise CorrectionConflict("근태 또는 급여가 확정된 기간입니다.")


class AttendanceAuditPolicy:
    @staticmethod
    @contextmanager
    def track(repo,session,key,action,reason):
        audit=AuditService(repo.conn,session.branch_id,AuditActor.admin(session.admin_id))
        def snapshot():
            s=audit.repo.snapshot(session.branch_id,"attendance_records",key)
            return None if s is None else s.public
        before=snapshot()
        with audit.track("attendance_records",key,action,reason):
            yield
            repo.append(key,action,before,snapshot(),reason,session.admin_id)


class AttendanceCorrectionService:
    def __init__(self,access,*,now=time.time):
        if not isinstance(access,AdminSessionAccess):
            raise SessionRequired("관리자 로그인이 필요합니다.")
        self.access,self.now=access,now

    @contextmanager
    def _scope(self,write=False):
        with self.access.authorized_connection(write=write) as (conn,session):
            if session.role not in (ADMIN,SUPER_ADMIN):
                raise SessionRequired("관리자 계정이 필요합니다.")
            if schema_version(conn) not in (11, 12):
                raise CorrectionError("근태 수정에는 v11~v12 DB가 필요합니다.")
            try:
                yield AttendanceCorrectionRepository(conn,session.branch_id),session
            except sqlite3.IntegrityError as exc:
                raise CorrectionConflict("근무시간 중복, 확정 상태 또는 저장 제약을 확인하세요.") from exc
            except sqlite3.Error as exc:
                raise CorrectionError("근태 DB 처리 실패") from exc

    def get(self,record_id):
        with self._scope() as (repo,_):
            row=repo.get(record_id)
            if row is None:
                raise CorrectionError("근무 기록을 찾을 수 없습니다.")
            return row

    def history(self,record_id):
        with self._scope() as (repo,_):
            return repo.history(record_id)

    def create(self,employee_id,start,end,*,reason,breaks=None,no_break=False):
        if end is None:
            raise CorrectionError("수동 등록은 출근·퇴근 시각이 모두 필요합니다.")
        return self._save(None,employee_id,start,end,reason,breaks,no_break,"CREATE")

    def complete_missing_checkin(self,employee_id,start,checkout_event_id,*,reason,breaks=None,no_break=False):
        """Keep a rejected checkout as REVIEW evidence, never synthesize an RFID event."""
        return self._save(None,employee_id,start,None,reason,breaks,no_break,"CREATE",
                          checkout_event=checkout_event_id)

    def correct(self,expected,*,reason,start=None,end=None,breaks=None,no_break=None):
        return self._change(expected,start,end,reason,breaks,no_break,"UPDATE")

    def void(self,expected,*,reason):
        return self._change(expected,None,None,reason,None,None,"VOID")

    def mark_missing_checkout(self,expected,*,reason):
        return self._change(expected,None,None,reason,None,None,"REVIEW")

    def _change(self,expected,start,end,reason,breaks,no_break,action):
        if not isinstance(expected,Record):
            raise CorrectionError("조회한 기록이 필요합니다.")
        return self._save(expected,expected.employee_id,start,end,reason,breaks,no_break,action)

    def _save(self,expected,employee,start,end,reason,breaks,no_break,action,*,checkout_event=None):
        reason=AttendanceValidationPolicy.reason(reason)
        with self._scope(True) as (repo,session):
            conn=repo.conn
            key=expected.record_id if expected else str(uuid4())
            old=repo.get(key)
            if old!=expected:
                raise CorrectionConflict("기록이 변경되었습니다. 다시 조회하세요.")
            person=conn.execute("""SELECT hired_on,resigned_on,deleted_at FROM employees
                WHERE employee_id=? AND branch_id=?""",(employee,session.branch_id)).fetchone()
            if not person or person[2] is not None:
                raise CorrectionError("해당 지점의 직원을 확인하세요.")
            if old:
                start=old.check_in_at if start is None else start
                end=old.check_out_at if end is None else end
                AttendanceLockPolicy.check(conn,employee,old.work_date,old.work_date,old)
            if not old and end is None:
                evidence=conn.execute("""SELECT e.tagged_at FROM attendance_events e
                    JOIN card_assignments a ON a.assignment_id=e.assignment_id AND a.branch_id=e.branch_id
                    WHERE e.event_id=? AND e.outcome='REVIEW' AND e.reason='NO_OPEN_SESSION'
                    AND e.branch_id=? AND a.employee_id=? AND e.input_source='HID'
                    AND NOT EXISTS(SELECT 1 FROM attendance_event_reviews v
                      WHERE v.event_id=e.event_id AND v.resolution IN ('LINKED','IGNORED'))""",
                    (checkout_event,session.branch_id,employee)).fetchone()
                if not evidence:
                    raise CorrectionConflict("연결 가능한 퇴근 태그이 없습니다.")
                end=evidence[0]
            now=int(self.now())
            day=old.work_date if action=="VOID" else AttendanceValidationPolicy.day(start,now)
            if end is not None and action!="VOID":
                AttendanceValidationPolicy.day(end,now)
                if end<=start:
                    raise CorrectionError("퇴근은 출근 이후여야 합니다.")
            if action!="VOID" and (day<person[0] or (person[1] and day>person[1])):
                raise CorrectionError("재직 기간을 확인하세요.")
            last=AttendanceValidationPolicy.day(end-1,now) if end and action!="VOID" else day
            AttendanceLockPolicy.check(conn,employee,day,last,None)
            if no_break is not None and type(no_break) is not bool:
                raise CorrectionError("휴게 없음 여부를 확인하세요.")
            if no_break and (breaks not in (None, [], ()) or end is None):
                raise CorrectionError("휴게 없음 설정과 충돌합니다.")
            if no_break:
                breaks=[]
            spans=None if breaks is None else AttendanceValidationPolicy.breaks(breaks,start,end)
            zero=int(no_break if no_break is not None else
                     (old.no_break_confirmed if old and spans is None else 0))
            status,review,missing="COMPLETED",None,0
            if old:
                if action=="VOID":
                    status,review="VOID",reason
                elif action=="REVIEW":
                    if old.status!="OPEN" or end is not None:
                        raise CorrectionConflict("진행 중인 기록만 퇴근 누락으로 분리할 수 있습니다.")
                    status,review,missing="REVIEW",reason,1
                elif end is None or (old.status=="REVIEW" and old.check_out_at is not None):
                    status,missing=old.status,old.missing_checkout
                    if status=="REVIEW":
                        review=conn.execute("SELECT review_reason FROM attendance_records WHERE record_id=?",
                                            (key,)).fetchone()[0]
                same_breaks=spans is None or (all(b.source=="MANUAL" for b in old.breaks) and
                    spans==[(b.start_at,b.end_at) for b in old.breaks])
                if same_breaks:
                    spans=None
                if same_breaks and (start,end,zero,status,missing)==(
                    old.check_in_at,old.check_out_at,old.no_break_confirmed,old.status,old.missing_checkout):
                    raise CorrectionError("변경 사항이 없습니다.")
            with AttendanceAuditPolicy.track(repo,session,key,action,reason):
                if old:
                    if spans is not None:
                        repo.replace_breaks(key,[])
                    if repo.update(old,day,start,end,status,review,missing,zero)!=1:
                        raise CorrectionConflict("기록을 다시 조회하세요.")
                else:
                    repo.insert(key,employee,day,start,end)
                    if zero:
                        conn.execute("UPDATE attendance_records SET no_break_confirmed=1 WHERE record_id=?",(key,))
                if checkout_event is not None:
                    review=str(uuid4())
                    audit=AuditService(conn,session.branch_id,AuditActor.admin(session.admin_id))
                    with audit.track("attendance_event_reviews",review,"REVIEW",reason):
                        conn.execute("""INSERT INTO attendance_event_reviews(review_id,event_id,record_id,
                            admin_id,resolution,reason) VALUES(?,?,?,?,'LINKED',?)""",
                            (review,checkout_event,key,session.admin_id,reason))
                if spans:
                    repo.replace_breaks(key,spans)
            from app.services.attendance_decision import invalidate
            for changed in {day,old.work_date if old else day}:
                invalidate(repo,session,employee,changed,changed)
            return repo.get(key)
