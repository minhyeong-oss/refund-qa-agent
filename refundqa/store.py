import hashlib
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import DATABASE, PLANNER, PROJECT, SOURCE, STATE
from .plans import plan_key

SPACE = hashlib.sha256("|".join([PROJECT, SOURCE, PLANNER, os.getenv("BEDROCK_KB_ID", "")]).encode()).hexdigest()[:24]
POSTGRES = bool(DATABASE)
SCHEMA = [
    """CREATE TABLE IF NOT EXISTS refundqa_settings
       (space TEXT PRIMARY KEY, expiry_revision TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS refundqa_plans
       (id TEXT PRIMARY KEY, space TEXT NOT NULL, created_at TEXT NOT NULL, report TEXT NOT NULL,
        report_source TEXT NOT NULL, scene TEXT NOT NULL, revision TEXT NOT NULL, rule_json TEXT NOT NULL,
        proposal_json TEXT NOT NULL, approved_by TEXT, approved_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS refundqa_runs
       (id TEXT PRIMARY KEY, plan_id TEXT NOT NULL REFERENCES refundqa_plans(id),
        build TEXT NOT NULL, created_at TEXT NOT NULL, status TEXT NOT NULL, checks_json TEXT NOT NULL,
        note TEXT NOT NULL, draft TEXT NOT NULL, assigned_to TEXT, due TEXT, accepted_by TEXT, accepted_at TEXT)""",
    """CREATE INDEX IF NOT EXISTS refundqa_runs_plan ON refundqa_runs(plan_id, created_at)""",
    """CREATE TABLE IF NOT EXISTS refundqa_trials
       (id TEXT PRIMARY KEY, build TEXT NOT NULL, remaining INTEGER NOT NULL, age INTEGER NOT NULL,
        transactions INTEGER NOT NULL, attempts INTEGER NOT NULL)""",
]


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


@contextmanager
def connect(write=False):
    if POSTGRES:
        import psycopg
        from psycopg.rows import dict_row
        c = psycopg.connect(DATABASE, row_factory=dict_row, connect_timeout=5)
    else:
        STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
        c = sqlite3.connect(STATE / "refundqa.sqlite3", timeout=8, isolation_level=None)
        c.row_factory = sqlite3.Row
    try:
        if not POSTGRES:
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield c
        c.commit()
    except BaseException:
        c.rollback()
        raise
    finally:
        c.close()


def sql(c, statement, args=()):
    return c.execute(statement.replace("?", "%s") if POSTGRES else statement, args)


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def unpack(row):
    if row is None:
        return None
    data = dict(row)
    for key in tuple(data):
        if key.endswith("_json"):
            data[key[:-5]] = json.loads(data.pop(key))
    return data


def init():
    if POSTGRES and not DATABASE.startswith(("postgresql://", "postgres://")):
        raise ValueError("DATABASE_URL 형식을 확인해 주세요.")
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with connect(True) as c:
        for statement in SCHEMA:
            c.execute(statement)
        sql(c, "INSERT INTO refundqa_settings VALUES (?,?) ON CONFLICT(space) DO NOTHING", (SPACE, "R1"))


def revision():
    with connect() as c:
        return sql(c, "SELECT expiry_revision FROM refundqa_settings WHERE space=?", (SPACE,)).fetchone()["expiry_revision"]


def set_revision(value):
    with connect(True) as c:
        sql(c, "UPDATE refundqa_settings SET expiry_revision=? WHERE space=?", (value, SPACE))


def save(report, report_source, rule, plan):
    key = plan_key(rule, plan, SPACE, report, report_source)
    with connect(True) as c:
        sql(c, """INSERT INTO refundqa_plans
            (id,space,created_at,report,report_source,scene,revision,rule_json,proposal_json)
            VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
            (key, SPACE, now(), report, report_source, rule.scene, rule.revision,
             encode(rule.model_dump()), encode(plan.model_dump())))
    return key


def get_plan(key):
    with connect() as c:
        data = unpack(sql(c, "SELECT * FROM refundqa_plans WHERE id=? AND space=?", (key, SPACE)).fetchone())
        if data:
            data["runs"] = [unpack(r) for r in sql(c, "SELECT * FROM refundqa_runs WHERE plan_id=? ORDER BY created_at DESC", (key,))]
        return data


def list_plans():
    with connect() as c:
        return [dict(r) for r in sql(c, """SELECT p.id,p.scene,p.revision,p.created_at,p.approved_at,
            (SELECT r.status FROM refundqa_runs r WHERE r.plan_id=p.id ORDER BY r.created_at DESC LIMIT 1) AS latest
            FROM refundqa_plans p WHERE space=? ORDER BY created_at DESC LIMIT 100""", (SPACE,))]


def approve(key, name):
    with connect(True) as c:
        sql(c, """UPDATE refundqa_plans SET approved_by=?, approved_at=?
                  WHERE id=? AND space=? AND approved_at IS NULL""", (name, now(), key, SPACE))


def new_run(key, build, run_id):
    with connect(True) as c:
        sql(c, """UPDATE refundqa_runs SET status='blocked', note='이전 실행이 중단됐습니다. 새 검사로 재시도해 주세요.'
                  WHERE status='running' AND plan_id IN (SELECT id FROM refundqa_plans WHERE space=?)""", (SPACE,))
        cursor = sql(c, """INSERT INTO refundqa_runs
            (id,plan_id,build,created_at,status,checks_json,note,draft) VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO NOTHING""", (run_id, key, build, now(), "running", "[]", "", ""))
        if not cursor.rowcount:
            old = sql(c, "SELECT plan_id,build FROM refundqa_runs WHERE id=?", (run_id,)).fetchone()
            if old["plan_id"] != key or old["build"] != build:
                raise ValueError("실행 ID가 다른 검사에 사용됐습니다.")
            return False
        return True


def finish(run_id, status, checks, note, draft):
    with connect(True) as c:
        sql(c, "UPDATE refundqa_runs SET status=?,checks_json=?,note=?,draft=? WHERE id=? AND status='running'",
            (status, encode(checks), note, draft, run_id))


def assign(key, run_id, owner, due):
    with connect(True) as c:
        count = sql(c, "UPDATE refundqa_runs SET assigned_to=?,due=? WHERE plan_id=? AND id=? AND status='failed'",
                    (owner, due, key, run_id)).rowcount
        if not count:
            raise ValueError("수정이 필요한 실행을 선택해 주세요.")


def accept(key, run_id, reviewer):
    with connect(True) as c:
        current = sql(c, "SELECT * FROM refundqa_runs WHERE id=? AND plan_id=?", (run_id, key)).fetchone()
        if not current or current["status"] not in ("passed", "accepted"):
            raise ValueError("모든 검사 항목을 통과한 빌드만 승인할 수 있습니다.")
        latest = sql(c, "SELECT id FROM refundqa_runs WHERE plan_id=? AND build=? ORDER BY created_at DESC LIMIT 1",
                     (key, current["build"])).fetchone()
        if latest["id"] != run_id:
            raise ValueError("해당 빌드의 최신 실행을 확인해 주세요.")
        sql(c, """UPDATE refundqa_runs SET status='accepted',accepted_by=?,accepted_at=?
                  WHERE id=? AND status='passed'""", (reviewer, now(), run_id))


def create_trial(build, balance, age):
    trial = uuid.uuid4().hex
    with connect(True) as c:
        sql(c, "INSERT INTO refundqa_trials VALUES (?,?,?,?,0,0)", (trial, build, balance, age))
    return trial


def trial_info(trial):
    with connect() as c:
        return unpack(sql(c, "SELECT * FROM refundqa_trials WHERE id=?", (trial,)).fetchone())


def submit_trial(trial, amount):
    with connect(True) as c:
        suffix = " FOR UPDATE" if POSTGRES else ""
        item = sql(c, "SELECT * FROM refundqa_trials WHERE id=?" + suffix, (trial,)).fetchone()
        if not item:
            return None
        remaining, count = item["remaining"], item["transactions"]
        if remaining == 0 and count:
            code = "ALREADY_REFUNDED"
        elif item["age"] > 7:
            code = "WINDOW_EXPIRED"
        elif amount > remaining:
            code = "LIMIT_EXCEEDED"
        else:
            code = "REFUNDED"
            remaining -= amount
            count += 1
        seq = item["attempts"] + 1
        sql(c, "UPDATE refundqa_trials SET remaining=?,transactions=?,attempts=? WHERE id=?",
            (remaining, count, seq, trial))
        return {"trial": trial, "build": item["build"], "code": code, "attempt": seq}


def remove_trial(trial):
    with connect(True) as c:
        sql(c, "DELETE FROM refundqa_trials WHERE id=?", (trial,))
