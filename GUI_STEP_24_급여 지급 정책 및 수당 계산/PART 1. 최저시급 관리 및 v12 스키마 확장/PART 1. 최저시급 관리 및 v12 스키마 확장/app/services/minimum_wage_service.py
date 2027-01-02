"""Authenticated policy maintenance. The statutory rate is global in v11/v12."""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import date,timedelta
from urllib.parse import urlsplit
import sqlite3

from app.database.schema_versions import schema_version,supports_attendance_schema
from app.infrastructure.system_clock import today_kst
from app.models.auth import ADMIN,SUPER_ADMIN
from app.repositories.minimum_wage_repository import MinimumWageRepository,Wage
from app.services.attendance_decision import audit,require,Validation,CorrectionError

OPEN_END="9999-12-31"


@dataclass(frozen=True)
class WageInput:
    first:str
    last:str
    amount:int
    title:str
    url:str
    verified:str
    note:str=""


class PolicyPeriodValidator:
    @staticmethod
    def day(value):
        try:
            d=date.fromisoformat(value)
        except (TypeError,ValueError):
            raise CorrectionError("날짜는 YYYY-MM-DD 형식으로 입력하세요.") from None
        require(value==d.isoformat() and date(1900,1,1)<=d<=date(9998,12,31),"날짜 범위를 확인하세요.")
        return d

    @classmethod
    def bounds(cls,first,last):
        a=cls.day(first)
        b=cls.day(last)+timedelta(days=1) if last else date.max
        require(a<b,"적용 마지막 날이 시작일보다 빠릅니다.")
        return first,b.isoformat()

    @staticmethod
    def available(repo,a,b,ignore=None):
        require(all(w.wage_rule_id==ignore for w in repo.search(a,b)),"기존 최저시급 적용 기간과 겹칩니다.")


class PayrollPolicyLockPolicy:
    @staticmethod
    def check(repo,a,b):
        if a>=b:
            return
        require(not repo.conn.execute("""SELECT 1 FROM payroll WHERE status='FINAL'
            AND period_start<? AND period_end>? LIMIT 1""",(b,a)).fetchone(),
            "급여 확정 기간입니다. 급여 정정 절차가 필요합니다.")


class PolicyVersionPolicy:
    @staticmethod
    def current(repo,expected):
        require(isinstance(expected,Wage) and repo.get(expected.wage_rule_id)==expected,
                "다른 관리자가 변경했습니다. 새로고침 후 다시 시도하세요.")


class PayrollPolicyAuditPolicy:
    @staticmethod
    def record(repo,s,old,new,reason):
        audit(repo,s,"minimum_wages",new.wage_rule_id,asdict(old) if old else None,
              asdict(new),reason,"UPDATE" if old else "CREATE")


class MinimumWageService:
    def __init__(self,access,*,today=today_kst):
        self.access=access
        self.today=today

    @contextmanager
    def scope(self,write=False):
        with self.access.authorized_connection(write=write) as (conn,s):
            require(s.role in (ADMIN,SUPER_ADMIN) and (not write or s.role==SUPER_ADMIN),
                    "최고 관리자만 급여 정책을 변경할 수 있습니다.")
            require(schema_version(conn)==12 and supports_attendance_schema(conn),
                    "최저시급 관리에는 v12 DB가 필요합니다.")
            try:
                yield MinimumWageRepository(conn),s
            except sqlite3.IntegrityError as exc:
                raise CorrectionError("저장 실패 · 기간 중복, 마감 상태 또는 감사 로그를 확인하세요.") from exc

    def at(self,day):
        PolicyPeriodValidator.day(day)
        with self.scope() as (repo,s):
            return repo.at(day)

    def list(self,first="1900-01-01",last="",history=False):
        a,b=PolicyPeriodValidator.bounds(first,last)
        with self.scope() as (repo,s):
            return repo.search(a,b,history),repo.at(self.today().isoformat()),s.role==SUPER_ADMIN

    def validate(self,data):
        require(type(data) is WageInput and isinstance(data.last,str),"입력값 확인 필요")
        a,b=PolicyPeriodValidator.bounds(data.first,data.last)
        require(type(data.amount) is int and 0<data.amount<=9223372036854775807,"시급은 양의 정수로 입력하세요.")
        for text,lo,hi in ((data.title,1,200),(data.url,1,2048),(data.note,0,500)):
            require(isinstance(text,str) and lo<=len(text.strip())<=hi and text.strip().isprintable(),
                    "출처(1~200자), URL(1~2048자), 비고(최대 500자)를 확인하세요.")
        try:
            url=urlsplit(data.url.strip())
            ok=url.scheme in ('http','https') and url.hostname and url.username is None and url.port!=0
        except ValueError:
            ok=False
        require(ok and not any(ch.isspace() or ch==chr(92) for ch in data.url.strip()),
                "공식 고시의 http 또는 https URL을 입력하세요.")
        require(PolicyPeriodValidator.day(data.verified)<=self.today(),"확인일은 오늘까지 가능합니다.")
        return a,b,data.amount,data.url.strip(),data.title.strip(),data.verified,data.note.strip()

    def save(self,data,reason,expected=None):
        """Same start corrects a version. Later start splits it atomically."""
        reason=Validation.reason(reason)
        values=self.validate(data)
        a,b=values[:2]
        with self.scope(True) as (repo,s):
            old=expected
            if old is not None:
                PolicyVersionPolicy.current(repo,old)
                require(old.effective_from<=a<old.effective_to,"선택 정책의 적용 기간 안에서 시작일을 지정하세요.")
            PolicyPeriodValidator.available(repo,a,b,old.wage_rule_id if old else None)
            if old and a==old.effective_from:
                prior=(old.effective_from,old.effective_to,old.hourly_wage_krw,old.source_url,
                       old.source_title,old.verified_on,old.note)
                require(values!=prior,"변경된 항목이 없습니다.")
                if data.amount!=old.hourly_wage_krw:
                    PayrollPolicyLockPolicy.check(repo,a,max(b,old.effective_to))
                else:
                    PayrollPolicyLockPolicy.check(repo,min(b,old.effective_to),max(b,old.effective_to))
                new=repo.update(old,values,s.admin_id)
            else:
                PayrollPolicyLockPolicy.check(repo,a,max(b,old.effective_to) if old else b)
                if old:
                    require(b>=old.effective_to,"기간 분할 시 기존 마지막 날을 유지하세요. 단축은 별도 정정하세요.")
                    shortened=repo.update(old,(old.effective_from,a,old.hourly_wage_krw,old.source_url,
                          old.source_title,old.verified_on,old.note),s.admin_id)
                    PayrollPolicyAuditPolicy.record(repo,s,old,shortened,reason)
                new=repo.insert(values,s.admin_id,old.wage_rule_id if old else None)
                old=None
            PayrollPolicyAuditPolicy.record(repo,s,old,new,reason)
            return new
