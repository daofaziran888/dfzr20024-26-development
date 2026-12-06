"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3
from typing import Any

from app.seed import SEED_ROWS


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            # 更正刊行申请/回执与刊行待办：独立于模块 JSON 的持久办理记录，
            # 进程中断或重启后仍可按原编号取回真实结果。
            db.execute(
                "CREATE TABLE IF NOT EXISTS correction_requests "
                "(application_no TEXT PRIMARY KEY, record TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS publication_todos "
                "(todo_no TEXT PRIMARY KEY, record TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def transaction(self):
        """跨模块 JSON 行与专用办理表的单个立即写事务，异常整体回滚。"""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            token = self.active.set((db, "__transaction__", {}))
            try:
                yield db
            finally:
                self.active.reset(token)

    def write_module(self, db, module: str, records: list[dict[str, Any]]) -> None:
        """在事务连接内把模块记录快照写回 modules 表。"""
        db.execute(
            "UPDATE modules SET records=? WHERE name=?",
            (json.dumps(records, ensure_ascii=False), module),
        )

    def save_json_row(self, table: str, key_column: str, key: str, record: dict[str, Any]) -> None:
        """持久化一条专用办理记录（按主键 upsert）。"""
        with closing(self.connect()) as db, db:
            db.execute(
                f"CREATE TABLE IF NOT EXISTS {table} "
                f"({key_column} TEXT PRIMARY KEY, record TEXT NOT NULL)"
            )
            db.execute(
                f"INSERT INTO {table}({key_column}, record) VALUES (?,?) "
                f"ON CONFLICT({key_column}) DO UPDATE SET record=excluded.record",
                (key, json.dumps(record, ensure_ascii=False)),
            )

    def load_json_row(self, table: str, key_column: str, key: str) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            try:
                row = db.execute(
                    f"SELECT record FROM {table} WHERE {key_column}=?", (key,)
                ).fetchone()
            except sqlite3.OperationalError:
                return None
        return json.loads(row[0]) if row else None

    def load_json_rows(self, table: str) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            try:
                rows = db.execute(f"SELECT record FROM {table} ORDER BY rowid").fetchall()
            except sqlite3.OperationalError:
                return []
        return [json.loads(item[0]) for item in rows]

    @contextmanager
    def edit(self, module):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = self.read(db, module)
            token = self.active.set((db, module, records))
            try:
                yield
                db.execute(
                    "UPDATE modules SET records=? WHERE name=?",
                    (json.dumps(records, ensure_ascii=False), module),
                )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def rows(self, module):
        active = self.active.get()
        if active:
            db, current, records = active
            return records if module == current else self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
