"""v7: scheduled dates linked to contract versions; no actual attendance mutation."""
VARIABLE_SCHEDULE_SQL = (
    """CREATE TABLE employment_variable_shifts (
        term_id TEXT NOT NULL REFERENCES employment_terms(term_id) ON DELETE RESTRICT,
        work_date TEXT NOT NULL CHECK(length(work_date)=10 AND work_date BETWEEN '1970-01-01' AND '9998-12-31'
              AND date(work_date,'+0 days') IS NOT NULL AND date(work_date,'+0 days')=work_date),
        work_start_minute INTEGER NOT NULL CHECK(work_start_minute BETWEEN 0 AND 1439),
        work_end_minute INTEGER NOT NULL CHECK(work_end_minute>work_start_minute AND work_end_minute<work_start_minute+1440),
        break_start_minute INTEGER,
        break_end_minute INTEGER,
        PRIMARY KEY(term_id,work_date),
        CHECK((break_start_minute IS NULL AND break_end_minute IS NULL) OR
            (break_start_minute IS NOT NULL AND break_end_minute IS NOT NULL
             AND break_start_minute>=work_start_minute AND break_end_minute<=work_end_minute
             AND break_end_minute>break_start_minute
             AND break_end_minute-break_start_minute<work_end_minute-work_start_minute))
    ) STRICT""",
)
# Compensation/contract changes remove old rows within the same audited transaction
# BEFORE changing the parent period. Enforce period/type even for direct SQL.
for event in ("INSERT","UPDATE"):
    exclusion = " AND NOT (s.term_id=OLD.term_id AND s.work_date=OLD.work_date)" if event=="UPDATE" else ""
    VARIABLE_SCHEDULE_SQL += (f"""CREATE TRIGGER tr_variable_shift_{event.lower()} BEFORE {event} ON employment_variable_shifts
        WHEN NOT EXISTS(SELECT 1 FROM employment_terms t WHERE t.term_id=NEW.term_id
                       AND t.schedule_type='VARIABLE' AND t.conditions_confirmed=1
                       AND t.effective_from<=NEW.work_date AND (t.effective_to IS NULL OR NEW.work_date<t.effective_to))
          OR EXISTS(SELECT 1 FROM employment_variable_shifts s
                    JOIN employment_terms old_t ON old_t.term_id=s.term_id
                    JOIN employment_terms new_t ON new_t.term_id=NEW.term_id
                    WHERE old_t.employee_id=new_t.employee_id
                      AND s.work_date BETWEEN date(NEW.work_date,'-1 day') AND date(NEW.work_date,'+1 day')
                      AND julianday(s.work_date)*1440+s.work_start_minute<julianday(NEW.work_date)*1440+NEW.work_end_minute
                      AND julianday(NEW.work_date)*1440+NEW.work_start_minute<julianday(s.work_date)*1440+s.work_end_minute{exclusion})
        BEGIN SELECT RAISE(ABORT,'Invalid or overlapping variable shift'); END""",)
VARIABLE_SCHEDULE_SQL += ("""CREATE TRIGGER tr_variable_shift_term_update
      BEFORE UPDATE OF schedule_type, conditions_confirmed, effective_from,effective_to ON employment_terms
      WHEN EXISTS(SELECT 1 FROM employment_variable_shifts s WHERE s.term_id=OLD.term_id
                  AND (NEW.schedule_type<>'VARIABLE' OR NEW.conditions_confirmed<>1 OR
                      s.work_date<NEW.effective_from OR (NEW.effective_to IS NOT NULL AND s.work_date>=NEW.effective_to)))
      BEGIN SELECT RAISE(ABORT,'Variable shift outside updated contract'); END""",)
