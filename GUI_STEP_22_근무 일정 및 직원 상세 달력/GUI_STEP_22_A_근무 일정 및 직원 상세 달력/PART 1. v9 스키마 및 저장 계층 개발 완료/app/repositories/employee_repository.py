"""직원 조회 Repository."""

import sqlite3
import re
from app.database.schema_versions import PROFILE_SCHEMA_VERSIONS
from app.database.schema_versions import schema_version


class EmployeeRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self.profile = schema_version(conn) in PROFILE_SCHEMA_VERSIONS

    def get_employee(
        self, branch_id: str, employee_id: str
    ) -> sqlite3.Row | None:
        """지점과 고유 직원 ID를 기준으로 직원 1명을 조회한다."""

        # 비활성/퇴사 직원의 상태도 판단할 수 있도록
        # ACTIVE 상태만으로 필터링하지 않는다.
        cursor = self.conn.execute(
            """
            SELECT employee_id, branch_id, employee_code, name, phone,
                   hired_on, resigned_on, status, created_at, updated_at
            FROM employees
            WHERE branch_id = ? AND employee_id = ?
            """,
            (branch_id, employee_id),
        )
        return cursor.fetchone()

    def get_employee_by_code(
        self, branch_id: str, employee_code: str
    ) -> sqlite3.Row | None:
        """지점별 직원 관리번호로 조회한다."""
        cursor = self.conn.execute(
            """
            SELECT employee_id, branch_id, employee_code, name, phone,
                   hired_on, resigned_on, status, created_at, updated_at
            FROM employees
            WHERE branch_id = ? AND employee_code = ?
            """,
            (branch_id, employee_code),
        )
        return cursor.fetchone()

    # ---- STEP 19.2: v3 administrative persistence ----

    _ADMIN_SELECT = """SELECT e.employee_id, e.branch_id, b.branch_code,
        e.employee_code, e.name, e.phone, e.position, e.hired_on, e.resigned_on,
        e.status, e.created_at, e.updated_at, e.revision
        FROM employees e JOIN branches b ON b.branch_id=e.branch_id"""

    def _admin_select(self):
        if self.profile:
            return self._ADMIN_SELECT.replace(" FROM employees e", ", e.workplace_code, e.deleted_at, e.deleted_by FROM employees e")
        return self._ADMIN_SELECT

    def _visible(self):
        return " AND e.deleted_at IS NULL" if self.profile else ""

    @staticmethod
    def _record(row):
        from app.models.employee import Employee
        return None if row is None else Employee(**dict(row))

    def get(self, branch_id, employee_id):
        return self._record(self.conn.execute(
            self._admin_select() + " WHERE e.branch_id=? AND e.employee_id=?" + self._visible(),
            (branch_id, employee_id)).fetchone())

    def get_by_code(self, branch_id, code, *, include_deleted=False):
        return self._record(self.conn.execute(
            self._admin_select() + " WHERE e.branch_id=? AND e.employee_code=? COLLATE NOCASE" + ("" if include_deleted else self._visible()),
            (branch_id, code)).fetchone())

    def search(self, branch_id, *, keyword="", status=None, limit=100, offset=0,
               search_target="all", workplace=None, position=None):
        from app.models.employee import EmployeePage, EMPLOYEE_POSITIONS
        if (type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int
                or not 0 <= offset <= 2**31-1):
            raise ValueError("Invalid pagination")
        phone_keyword = (re.sub(r"[ ()-]", "", keyword)
                         if re.fullmatch(r"\+?[0-9 ()-]+", keyword) else keyword)
        phone_keyword = phone_keyword or keyword
        matches = {
            "name": ("instr(lower(e.name),lower(?))>0", keyword),
            "code": ("instr(lower(e.employee_code),lower(?))>0", keyword),
            "phone": ("instr(replace(replace(replace(replace(coalesce(e.phone,''),' ',''),'-',''),'(',''),')',''),?)>0", phone_keyword),
            "position": ("instr(lower(coalesce(e.position,'')),lower(?))>0", keyword),
        }
        if search_target not in ("all", "name", "code", "phone"):
            raise ValueError("Invalid search target")
        selected = tuple(matches.values()) if search_target == "all" else (matches[search_target],)
        where = " WHERE e.branch_id=? AND (? IS NULL OR e.status=?)" + self._visible()
        params = [branch_id, status, status]
        if keyword:
            where += " AND (" + " OR ".join(sql for sql, _ in selected) + ")"
            params.extend(value for _, value in selected)
        if workplace is not None:
            if self.profile:
                where += " AND coalesce(e.workplace_code,'')=?"
                params.append(workplace)
            elif workplace != "":
                where += " AND 0"
        if position == "__other__":
            where += " AND coalesce(e.position,'')<>'' AND e.position NOT IN (?,?,?)"
            params.extend(EMPLOYEE_POSITIONS)
        elif position is not None:
            where += " AND coalesce(e.position,'')=?"
            params.append(position)
        count = self.conn.execute("SELECT count(*) FROM employees e" + where, params).fetchone()[0]
        rows = self.conn.execute(self._admin_select() + where +
            " ORDER BY e.employee_code COLLATE NOCASE,e.employee_id LIMIT ? OFFSET ?",
            (*params, limit, offset))
        return EmployeePage(tuple(self._record(row) for row in rows), count, limit, offset)

    def _require_write(self):
        if not self.conn.in_transaction or self.conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise RuntimeError("Employee writes require a caller-owned transaction with foreign keys")

    def insert(self, branch_id, employee_id, data):
        self._require_write()
        params = (employee_id, branch_id, data.employee_code, data.name, data.phone,
                  data.position, data.hired_on, data.resigned_on, data.status)
        if self.profile:
            self.conn.execute("""INSERT INTO employees(employee_id,branch_id,employee_code,
                name,phone,position,hired_on,resigned_on,status,workplace_code)
                VALUES (?,?,?,?,?,?,?,?,?,?)""", (*params, data.workplace_code))
        else:
            self.conn.execute("""INSERT INTO employees(employee_id,branch_id,employee_code,
                name,phone,position,hired_on,resigned_on,status)
                VALUES (?,?,?,?,?,?,?,?,?)""", params)
        return self.get(branch_id, employee_id)

    def update(self, branch_id, employee_id, data, *, expected_revision):
        self._require_write()
        extra = ",workplace_code=?" if self.profile else ""
        params = (data.employee_code, data.name, data.phone, data.position,
                  data.hired_on, data.resigned_on, data.status)
        if self.profile:
            params += (data.workplace_code,)
        cursor = self.conn.execute("""UPDATE employees SET employee_code=?,name=?,
            phone=?,position=?,hired_on=?,resigned_on=?,status=?""" + extra + """,
            updated_at=unixepoch(),revision=revision+1
            WHERE branch_id=? AND employee_id=? AND revision=?""" +
            (" AND deleted_at IS NULL" if self.profile else ""),
            (*params, branch_id, employee_id, expected_revision))
        if cursor.rowcount != 1:
            from app.models.employee import EmployeeConflict
            raise EmployeeConflict()
        return self.get(branch_id, employee_id)

    def soft_delete(self, branch_id, employee_id, *, expected_revision, admin_id):
        self._require_write()
        cursor = self.conn.execute("""UPDATE employees
            SET deleted_at=unixepoch(),deleted_by=?,updated_at=unixepoch(),revision=revision+1,
                status=CASE WHEN status='ACTIVE' THEN 'INACTIVE' ELSE status END
            WHERE branch_id=? AND employee_id=? AND revision=? AND deleted_at IS NULL""",
            (admin_id, branch_id, employee_id, expected_revision))
        if cursor.rowcount != 1:
            from app.models.employee import EmployeeConflict
            raise EmployeeConflict()

    def has_open_attendance(self, branch_id, employee_id):
        return self.conn.execute("""SELECT 1 FROM attendance_records
            WHERE branch_id=? AND employee_id=? AND check_out_at IS NULL AND status<>'VOID' LIMIT 1""",
            (branch_id, employee_id)).fetchone() is not None

    def has_active_assignment(self, branch_id, employee_id):
        return self.conn.execute("""SELECT 1 FROM card_assignments
            WHERE branch_id=? AND employee_id=? AND returned_at IS NULL LIMIT 1""",
            (branch_id, employee_id)).fetchone() is not None

    def attendance_date_range(self, branch_id, employee_id):
        return tuple(self.conn.execute("""SELECT min(work_date),max(work_date)
            FROM attendance_records WHERE branch_id=? AND employee_id=?""",
            (branch_id, employee_id)).fetchone())
