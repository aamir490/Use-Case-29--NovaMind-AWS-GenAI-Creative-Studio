"""Durable offline/local controller store. SQLite is not an AgentCore cloud store.

BEGIN IMMEDIATE serializes admissions across processes. No network calls occur in
transactions. Only verified usage settlements release unused reservations.
"""
import json
import sqlite3
from contextlib import contextmanager


class CampaignStore:
    def __init__(self, path):
        self.path = str(path)
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS campaigns(id TEXT PRIMARY KEY, owner TEXT NOT NULL, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS budgets(id TEXT PRIMARY KEY, held INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    campaign TEXT NOT NULL, event TEXT NOT NULL);
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def create(self, campaign):
        with self.connection() as db:
            db.execute("INSERT INTO campaigns VALUES(?,?,?)", (campaign["id"], campaign["owner"], json.dumps(campaign)))

    def mutate(self, principal, campaign_id, fn):
        with self.connection() as db:
            row = db.execute("SELECT owner,body FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
            if not row or row[0] != principal.subject:
                raise PermissionError("NOT_FOUND")
            state = json.loads(row[1])
            result = fn(state, db)
            state["version"] += 1
            db.execute("UPDATE campaigns SET body=? WHERE id=?", (json.dumps(state), campaign_id))
            return result

    def read(self, principal, campaign_id):
        with self.connection() as db:
            row = db.execute("SELECT owner,body FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
            if not row or row[0] != principal.subject:
                raise PermissionError("NOT_FOUND")
            return json.loads(row[1])

    @staticmethod
    def audit(db, state, kind, **fields):
        db.execute("INSERT INTO audit(campaign,event) VALUES(?,?)",
                   (state["id"], json.dumps({"kind": kind, "version": state["version"], **fields})))

    @staticmethod
    def reserve(db, key, amount, limit):
        row = db.execute("SELECT held FROM budgets WHERE id=?", (key,)).fetchone()
        held = row[0] if row else 0
        if held + amount > limit:
            raise PermissionError("BUDGET_EXCEEDED")
        db.execute("INSERT INTO budgets VALUES(?,?) ON CONFLICT(id) DO UPDATE SET held=excluded.held", (key, held + amount))

    @staticmethod
    def settle(db, key, reserved, actual):
        if type(reserved) is not int or type(actual) is not int or reserved <= 0 or actual < 0:
            raise ValueError("INVALID_SETTLEMENT")
        row = db.execute("SELECT held FROM budgets WHERE id=?", (key,)).fetchone()
        if not row or row[0] < reserved:
            raise ValueError("RESERVATION_NOT_FOUND")
        db.execute("UPDATE budgets SET held=? WHERE id=?", (row[0] - reserved + actual, key))
