"""National KRW wage rates, not scoped by HR site. Caller owns transaction."""
from dataclasses import dataclass
from uuid import uuid4


@dataclass(frozen=True)
class Wage:
    wage_rule_id: str
    revision: int
    effective_from: str
    effective_to: str
    hourly_wage_krw: int
    source_url: str
    source_title: str | None
    verified_on: str | None
    note: str
    previous_rule_id: str | None


FIELDS = ",".join(Wage.__dataclass_fields__)


class MinimumWageRepository:
    def __init__(self,conn):
        self.conn=conn

    def get(self,key):
        row=self.conn.execute(f"SELECT {FIELDS} FROM minimum_wages WHERE wage_rule_id=?",(key,)).fetchone()
        return Wage(*row) if row else None

    def search(self,start,end,history=False):
        table="minimum_wage_versions" if history else "minimum_wages"
        return tuple(Wage(*r) for r in self.conn.execute(f"""SELECT {FIELDS} FROM {table}
            WHERE effective_from<? AND effective_to>? ORDER BY effective_from DESC,revision DESC""",(end,start)))

    def at(self,day):
        row=self.conn.execute(f"""SELECT {FIELDS} FROM minimum_wages
            WHERE effective_from<=? AND effective_to>?""",(day,day)).fetchone()
        return Wage(*row) if row else None

    def insert(self,values,admin,previous=None):
        key=str(uuid4())
        self.conn.execute("""INSERT INTO minimum_wages(effective_from,effective_to,hourly_wage_krw,
            source_url,source_title,verified_on,note,wage_rule_id,updated_by,updated_at,previous_rule_id)
            VALUES(?,?,?,?,?,?,?,?,?,unixepoch(),?)""",(*values,key,admin,previous))
        return self.get(key)

    def update(self,old,values,admin):
        cursor=self.conn.execute("""UPDATE minimum_wages SET effective_from=?,effective_to=?,
            hourly_wage_krw=?,source_url=?,source_title=?,verified_on=?,note=?,updated_by=?,
            updated_at=unixepoch(),revision=revision+1 WHERE wage_rule_id=? AND revision=?""",
            (*values,admin,old.wage_rule_id,old.revision))
        if cursor.rowcount!=1:
            raise ValueError("동시 변경 감지")
        return self.get(old.wage_rule_id)
