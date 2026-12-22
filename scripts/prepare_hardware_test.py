"""Create a NEW isolated hardware test DB; never modify an existing DB."""
import argparse
from pathlib import Path
import sqlite3
from uuid import uuid4
from app.infrastructure.rfid_reader import normalize_uid, validate_uid


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('a','b','c','d'):
        p.add_argument('--'+name, required=True, help='Actual reader UID')
    args = p.parse_args()
    uids = [normalize_uid(getattr(args,n)) for n in 'abcd']
    if not all(map(validate_uid,uids)) or len(set(uids)) != 4:
        p.error('Four distinct valid UIDs required')
    root = Path(__file__).resolve().parents[1]
    schema = (root/'app/database/schema_v1.sql').read_text(encoding='utf-8')
    path = root/'data/attendance_hardware_test.db'
    path.parent.mkdir(exist_ok=True)
    # Exclusive creation: never overwrite even if an existing DB is empty.
    with path.open('xb'): pass
    conn = sqlite3.connect(path)
    try:
        conn.executescript(schema)
        with conn:
            b,d,a = [str(uuid4()) for _ in range(3)]
            conn.execute('INSERT INTO branches(branch_id,branch_code,name) VALUES (?,?,?)',(b,'TEST-BR-001','Hardware test'))
            conn.execute('INSERT INTO devices(device_id,branch_id,device_code,name) VALUES (?,?,?,?)',(d,b,'TEST-DEV-001','Hardware test'))
            conn.execute('INSERT INTO admin_users(admin_id,username,password_hash,display_name,is_active) VALUES (?,?,?,?,0)',(a,'hardware_test','test-only','Test'))
            for i,uid in enumerate(uids[:3]):
                c=str(uuid4())
                conn.execute('INSERT INTO rfid_cards(card_id,branch_id,uid,card_number) VALUES (?,?,?,?)',(c,b,uid,f'HW-{i+1:03}'))
                if i<2:
                    e=str(uuid4())
                    conn.execute('INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES (?,?,?,?,?)',(e,b,f'EMP-{i+1:03}',('김민수','박철수')[i],'2026-01-01'))
                    conn.execute('INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,assigned_by) VALUES (?,?,?,?,?)',(str(uuid4()),b,c,e,a))
    finally:
        conn.close()
    print(f'Created {path}; card D deliberately unregistered')

if __name__=='__main__': main()
