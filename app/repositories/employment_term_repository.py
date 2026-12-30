"""Branch-scoped employment_terms persistence. No commits or auth bypasses.

The repository accepts v4 through v7 connections. The caller owns authentication and
the transaction. Reads include deleted employees' terms for historical
consumers; writes always require a visible employee.
"""
from app.database.schema_versions import schema_version, CONDITION_COLUMNS, SCHEDULE_COLUMNS
from app.models.variable_schedule import VariableShift, VARIABLE_SHIFT_FIELDS
from app.models.employment_term import (
    EmploymentTerm, EmploymentTermPage, EmploymentTermConflict,
    EmploymentTermNotFound, EmploymentTermUnavailable,
)

_FIELDS = tuple(f for f in EmploymentTerm.__dataclass_fields__ if f != "variable_shifts")
_INPUT_FIELDS = tuple(f for f in _FIELDS if f not in ("term_id", "employee_id", "created_at"))

_SCOPE = " WHERE e.branch_id=?"
_VISIBLE = " AND e.deleted_at IS NULL"


class EmploymentTermRepository:
    def __init__(self, conn):
        self.conn = conn
        version = schema_version(conn)
        self._variable = version >= 7
        fields = tuple(f for f in _FIELDS
                       if (version >= 5 or f not in CONDITION_COLUMNS)
                       and (version >= 6 or f not in SCHEDULE_COLUMNS))
        self._select = "SELECT " + ",".join("t." + f for f in fields) + " FROM employment_terms t JOIN employees e ON e.employee_id=t.employee_id"
        self._input_fields = tuple(f for f in _INPUT_FIELDS if f in fields)

    def _check_data_version(self, data):
        if data.variable_shifts and not self._variable:
            raise EmploymentTermUnavailable("날짜별 근무 일정 저장에는 v7 DB 마이그레이션이 필요합니다.")
        if "work_weekday_mask" not in self._input_fields and any(
            getattr(data, key) is not None for key in SCHEDULE_COLUMNS
        ):
            raise EmploymentTermUnavailable("요일·근무 시각 저장에는 v6 DB 마이그레이션이 필요합니다.")
        if "conditions_confirmed" not in self._input_fields and (
            data.conditions_confirmed or data.daily_scheduled_seconds is not None or data.daily_break_seconds is not None
        ):
            raise EmploymentTermUnavailable("근무조건 저장에는 v5 DB 마이그레이션이 필요합니다.")

    def _record(self, row):
        if row is None:
            return None
        shifts = ()
        if self._variable:
            shifts = tuple(VariableShift(*r) for r in self.conn.execute(
                "SELECT " + ",".join(VARIABLE_SHIFT_FIELDS) + " FROM employment_variable_shifts WHERE term_id=? ORDER BY work_date",
                (row["term_id"],)))
        return EmploymentTerm(**dict(row), variable_shifts=shifts)

    def _insert_shifts(self, term_id, shifts):
        if self._variable and shifts:
            self.conn.executemany("INSERT INTO employment_variable_shifts(term_id,"+
                ",".join(VARIABLE_SHIFT_FIELDS)+") VALUES(?,?,?,?,?,?)",
                ((term_id, *(getattr(s,k) for k in VARIABLE_SHIFT_FIELDS)) for s in shifts))

    def get(self, branch_id, term_id):
        return self._record(self.conn.execute(self._select + _SCOPE + " AND t.term_id=?",
                                              (branch_id, term_id)).fetchone())

    def history(self, branch_id, employee_id, *, limit=100, offset=0):
        if type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int or not 0 <= offset <= 2**31-1:
            raise ValueError("Invalid pagination")
        where = _SCOPE + " AND t.employee_id=?"
        params = (branch_id, employee_id)
        total = self.conn.execute("SELECT count(*) FROM employment_terms t JOIN employees e "
                                  "ON e.employee_id=t.employee_id" + where, params).fetchone()[0]
        rows = self.conn.execute(self._select + where + " ORDER BY t.effective_from DESC,t.term_id LIMIT ? OFFSET ?",
                                 (*params, limit, offset))
        return EmploymentTermPage(tuple(self._record(r) for r in rows), total, limit, offset)

    def applicable(self, branch_id, employee_id, on_date):
        # No ordering-based fallback: if corrupt legacy data match twice,
        # do not silently choose a contract for downstream payroll.
        rows = self.conn.execute(self._select + _SCOPE + """ AND t.employee_id=?
              AND t.effective_from<=? AND (t.effective_to IS NULL OR ?<t.effective_to)
              LIMIT 2""", (branch_id, employee_id, on_date, on_date)).fetchall()
        if len(rows) > 1:
            raise EmploymentTermUnavailable("중복 적용되는 근로계약이 있습니다. 관리자 검토가 필요합니다.")
        return self._record(rows[0]) if rows else None

    def applicable_many(self, branch_id, employee_ids, on_date):
        """Fetch current contracts for one bounded roster page in bulk.

        Return a map of unambiguous candidates and IDs with multiple matches.
        The caller owns a consistent read transaction and validates the
        employee's employment period and full term data. Never choose a winner
        when corrupt legacy data contain overlapping contracts.
        """
        employee_ids = tuple(dict.fromkeys(employee_ids))
        if len(employee_ids) > 500:
            raise ValueError("Invalid roster page size")
        if not employee_ids:
            return {}, frozenset()
        placeholders = ",".join("?" for _ in employee_ids)
        matches = {}
        ambiguous = set()
        for row in self.conn.execute(self._select + _SCOPE + _VISIBLE +
                f" AND t.employee_id IN ({placeholders})"
                " AND t.effective_from<=? AND (t.effective_to IS NULL OR ?<t.effective_to)",
                (branch_id, *employee_ids, on_date, on_date)):
            employee_id = row["employee_id"]
            if employee_id in ambiguous:
                continue
            if employee_id in matches:
                del matches[employee_id]
                ambiguous.add(employee_id)
            else:
                matches[employee_id] = row

        # No N+1 queries for the v7 calendar. Retrieve only child rows of
        # unambiguous current terms in the already branch-scoped page.
        by_term = {row["term_id"]: [] for row in matches.values()}
        if self._variable and by_term:
            placeholders = ",".join("?" for _ in by_term)
            fields = ",".join(VARIABLE_SHIFT_FIELDS)
            for row in self.conn.execute(
                f"SELECT term_id,{fields} FROM employment_variable_shifts"
                f" WHERE term_id IN ({placeholders}) ORDER BY term_id,work_date",
                tuple(by_term),
            ):
                by_term[row["term_id"]].append(VariableShift(*(row[f] for f in VARIABLE_SHIFT_FIELDS)))
        terms = {employee_id: EmploymentTerm(**dict(row), variable_shifts=tuple(by_term[row["term_id"]]))
                 for employee_id, row in matches.items()}
        return terms, frozenset(ambiguous)

    def overlaps(self, branch_id, employee_id, start, end, *, exclude_term_id=None):
        return self.conn.execute("""SELECT 1 FROM employment_terms t
              JOIN employees e ON e.employee_id=t.employee_id
              WHERE e.branch_id=? AND t.employee_id=?
                AND (? IS NULL OR t.effective_from<?)
                AND (t.effective_to IS NULL OR ?<t.effective_to)
                AND (? IS NULL OR t.term_id<>?) LIMIT 1""",
              (branch_id, employee_id, end, end, start, exclude_term_id, exclude_term_id)).fetchone() is not None

    def latest(self, branch_id, employee_id):
        return self._record(self.conn.execute(self._select + _SCOPE + " AND t.employee_id=?"
                                              " ORDER BY t.effective_from DESC,t.term_id LIMIT 1",
                                              (branch_id, employee_id)).fetchone())

    def has_final_payroll(self, branch_id, employee_id, start, end):
        return self.conn.execute("""SELECT 1 FROM payroll WHERE branch_id=? AND employee_id=?
            AND status='FINAL' AND period_end>? AND (? IS NULL OR period_start<?) LIMIT 1""",
            (branch_id, employee_id, start, end, end)).fetchone() is not None

    def _require_write(self):
        if not self.conn.in_transaction or self.conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise RuntimeError("Employment term writes require a caller-owned transaction with foreign keys")

    def insert(self, branch_id, employee_id, term_id, data):
        self._require_write()
        self._check_data_version(data)
        # Scope is enforced in the INSERT itself, not only in the service.
        cursor = self.conn.execute("INSERT INTO employment_terms(term_id,employee_id,"
              + ",".join(self._input_fields) + ") SELECT ?,e.employee_id,"
              + ",".join("?" for _ in self._input_fields)
              + " FROM employees e WHERE e.branch_id=? AND e.employee_id=?" + _VISIBLE,
              (term_id, *(getattr(data, f) for f in self._input_fields), branch_id, employee_id))
        if cursor.rowcount != 1:
            raise EmploymentTermNotFound()
        self._insert_shifts(term_id, data.variable_shifts)
        return self.get(branch_id, term_id)

    def update(self, branch_id, term_id, data, *, expected):
        self._require_write()
        self._check_data_version(data)
        # No revision column: compare the complete immutable snapshot
        # under the same write transaction before applying an update.
        before = self.get(branch_id, term_id)
        if before is None:
            raise EmploymentTermNotFound()
        if before != expected:
            raise EmploymentTermConflict()
        if not self.conn.execute("SELECT 1 FROM employees WHERE employee_id=? AND branch_id=? AND deleted_at IS NULL",
                                 (before.employee_id,branch_id)).fetchone():
            raise EmploymentTermNotFound()
        if self._variable:
            # Verified branch scope and immutable snapshot; delete child rows
            # first to allow tightening parent date range/type, then reinsert.
            self.conn.execute("DELETE FROM employment_variable_shifts WHERE term_id=?", (term_id,))
        cursor = self.conn.execute("UPDATE employment_terms SET "
              + ",".join(f + "=?" for f in self._input_fields)
              + """ WHERE term_id=? AND EXISTS(
                  SELECT 1 FROM employees e WHERE e.employee_id=employment_terms.employee_id
                    AND e.branch_id=? AND e.deleted_at IS NULL)""",
              (*(getattr(data, f) for f in self._input_fields), term_id, branch_id))
        if cursor.rowcount != 1:
            raise EmploymentTermNotFound()
        self._insert_shifts(term_id, data.variable_shifts)
        return self.get(branch_id, term_id)
