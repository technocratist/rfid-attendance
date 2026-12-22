PRAGMA integrity_check;
PRAGMA foreign_key_check;
SELECT event_id, datetime(tagged_at,'unixepoch','+9 hours') AS tagged_kst, normalized_uid,input_source,outcome,reason FROM attendance_events ORDER BY tagged_at,rowid;
SELECT employee_name,work_date,datetime(check_in_at,'unixepoch','+9 hours') AS in_kst,datetime(check_out_at,'unixepoch','+9 hours') AS out_kst,status,gross_seconds FROM v_attendance_summary ORDER BY check_in_at;
