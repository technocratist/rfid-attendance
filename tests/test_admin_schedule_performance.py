"""STEP 22-D 22.T-Q. Temporary v10 database, no production files."""
from contextlib import closing
from time import perf_counter

from app.database.connection import get_connection
from app.models.schedule_comparison import ScheduleComparisonCriteria
from app.services.schedule_comparison_service import (
    MonthlySubstitutionService, ScheduleComparisonService,
)
from test_admin_attendance_query import QueryFixture, ts


class MixedYearTests(QueryFixture):
    VERSION = 10

    def seed_year(self):
        records, plans, links = [], [], []
        for month in range(1, 13):
            for day in range(1, 21):
                date = f"2026-{month:02}-{day:02}"
                morning = ts(date + " 09:00")
                for i in range(60):
                    sub = i % 5 == 0
                    key = f"{date}-{i}"
                    start = morning + (21600 if sub else 0)
                    interval = (date, start, start + 21600)
                    record = (key, str(i), *interval)
                    records.append(record)
                    plans.append((*record, "EXTRA" if sub else "CONTRACTED", 0 if sub else 19800))
                    if sub:
                        # Original owner has a non-overlapping morning shift.
                        original = "orig-" + key
                        plans.append((original, str(i+1), *interval, "CONTRACTED", 19800))
                        links.append((key, original, key, self.owner.admin_id))
        with closing(get_connection(self.db)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.executemany("""INSERT INTO employees(employee_id,branch_id,employee_code,name,
                hired_on,workplace_code) VALUES(?,'b',?,?,'2026-01-01','SS_GN1')""",
                [(str(i), f"E{i:03}", f"Staff{i}") for i in range(60)])
            db.executemany("""INSERT INTO attendance_records(record_id,employee_id,work_date,
                check_in_at,check_out_at,branch_id,status) VALUES(?,?,?,?,?,'b','COMPLETED')""", records)
            db.executemany("""INSERT INTO work_schedules(schedule_id,employee_id,work_date,
                start_at,end_at,schedule_kind,contracted_seconds,planned_break_seconds,
                break_start_at,break_end_at) VALUES(?,?,?,?,?,?,?,1800,?,?)""",
                [(*r,r[3]+7200,r[3]+9000) for r in plans])
            db.executemany("""INSERT INTO break_records(break_id,record_id,duration_seconds,source)
                VALUES(?,?,1800,'MANUAL')""", [(r[0],r[0]) for r in records])
            db.executemany("""INSERT INTO work_schedule_substitutions(substitution_id,
                original_schedule_id,replacement_schedule_id,reason,created_by,workplace_code,
                reason_code) VALUES(?,?,?,'test',?,'SS_GN1','PERSONAL')""",links)
        self.integrity()

    def test_mixed_year_june_budget_and_totals(self):
        self.seed_year()
        now = lambda: ts("2027-01-01 00:00")
        compare = ScheduleComparisonService(self.access, now=now)
        roster = MonthlySubstitutionService(self.access, now=now)
        query = ScheduleComparisonCriteria(2026, 6)
        times = []
        for _ in range(3):
            start = perf_counter()
            view = compare.month(query)
            mid = perf_counter()
            stats = roster.month(query)
            end = perf_counter()
            times.extend((mid-start, end-mid))
            print(f"June comparison {mid-start:.4f}s, monthly roster {end-mid:.4f}s")
            self.assertEqual(view.statistics, stats)
            self.assertEqual(len(stats), 60)
            ids = [r.record_id for row in view.rows for r in row.records]
            self.assertEqual((len(ids),len(set(ids))), (1200,1200))
            self.assertEqual(sum(r.comparable_net_seconds or 0 for r in view.rows),1200*19800)
            self.assertEqual(sum(s.normal_days for s in stats),960)
            self.assertEqual(sum(s.count for s in stats),240)
            self.assertEqual(sum(s.planned_seconds for s in stats),240*19800)
            self.assertEqual(sum(s.actual_seconds for s in stats),240*19800)
        self.assertLessEqual(max(times),2.0)
