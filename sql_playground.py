#!/usr/bin/env python3
"""SQL Playground: curated in-memory SQLite datasets and read-only SELECT execution.

Each query gets a fresh in-memory database seeded from bundled rows, an authorizer
allowing only SELECT/READ/FUNCTION, query_only mode, an execution time budget and a
row cap. No filesystem DB, ATTACH, PRAGMA writes or DDL/DML are permitted.
"""
from __future__ import annotations

import math
import sqlite3
import time
from typing import Any, Dict, List

MAX_SQL_CHARS = 4000
DEFAULT_MAX_ROWS = 100
HARD_MAX_ROWS = 500
DEFAULT_TIMEOUT_MS = 1500

DATASETS: Dict[str, Dict[str, Any]] = {
    "school": {
        "title": "School records",
        "description": "Students, courses and enrollments for practicing SELECT, JOIN and GROUP BY.",
        "schema": """
        CREATE TABLE students (id INTEGER PRIMARY KEY, name TEXT, grade INTEGER, city TEXT);
        CREATE TABLE courses (id INTEGER PRIMARY KEY, title TEXT, teacher TEXT, credits INTEGER);
        CREATE TABLE enrollments (student_id INTEGER, course_id INTEGER, score INTEGER);
        INSERT INTO students VALUES (1,'Asha',10,'Pune'),(2,'Ravi',10,'Mumbai'),(3,'Meera',11,'Pune'),(4,'Kabir',9,'Nashik'),(5,'Zoya',11,'Mumbai');
        INSERT INTO courses VALUES (1,'Physics', 'Mr. Rao', 4),(2,'Biology','Ms. Iyer',3),(3,'History','Mr. Sen',2),(4,'Computer Science','Ms. Khan',4);
        INSERT INTO enrollments VALUES (1,1,88),(1,2,92),(2,1,71),(2,3,64),(3,2,95),(3,4,81),(4,3,58),(5,1,77),(5,4,90),(2,4,69);
        """,
    },
    "shop": {
        "title": "Small online shop",
        "description": "Customers, products and orders with a few NULLs and duplicates for SQL practice.",
        "schema": """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, city TEXT);
        CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT, category TEXT, price REAL);
        CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER, product_id INTEGER, quantity INTEGER, ordered_on TEXT);
        INSERT INTO customers VALUES (1,'Asha','Pune'),(2,'Ravi','Mumbai'),(3,'Meera','Pune'),(4,'Kabir',NULL),(5,'Zoya','Delhi');
        INSERT INTO products VALUES (1,'Notebook','stationery',45.0),(2,'Pen','stationery',15.0),(3,'Backpack','bags',799.0),(4,'Lamp','home',650.0),(5,'Bottle','home',249.0);
        INSERT INTO orders VALUES (1,1,1,3,'2026-11-02'),(2,1,2,10,'2026-11-02'),(3,2,3,1,'2026-11-05'),(4,2,2,4,'2026-11-06'),(5,3,4,1,'2026-11-09'),(6,3,5,2,'2026-11-09'),(7,5,1,2,'2026-11-12'),(8,5,3,1,'2026-11-15'),(9,4,5,1,'2026-11-16');
        """,
    },
    "library": {
        "title": "City library",
        "description": "Books, members and loans for practicing LEFT JOIN, dates and aggregates.",
        "schema": """
        CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT, author TEXT, year INTEGER, copies INTEGER);
        CREATE TABLE members (id INTEGER PRIMARY KEY, name TEXT, joined TEXT);
        CREATE TABLE loans (id INTEGER PRIMARY KEY, book_id INTEGER, member_id INTEGER, returned TEXT);
        INSERT INTO books VALUES (1,'The Little Prince','Saint-Exupery',1943,3),(2,'Wings of Fire','Kalam',1999,2),(3,'Matilda','Dahl',1988,4),(4,'Godan','Premchand',1936,1);
        INSERT INTO members VALUES (1,'Asha','2026-01-10'),(2,'Ravi','2026-02-14'),(3,'Meera','2026-03-01');
        INSERT INTO loans VALUES (1,1,1,'2026-04-02'),(2,2,1,'2026-04-20'),(3,1,2,NULL),(4,3,2,'2026-05-05'),(5,4,3,NULL);
        """,
    },
}


class SqlError(ValueError):
    pass


def list_datasets() -> List[Dict[str, Any]]:
    out = []
    for name, ds in DATASETS.items():
        schema = str(ds.get("schema") or "")
        tables = []
        try:
            conn = sqlite3.connect(":memory:")
            try:
                conn.executescript(schema)
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
                    tname = str(row[0])
                    count = conn.execute('SELECT count(*) FROM "%s"' % tname.replace('"', '""')).fetchone()[0]
                    tables.append({"name": tname, "rows": int(count)})
            finally:
                conn.close()
        except Exception:
            tables = []
        out.append({"name": name, "title": ds.get("title") or name, "description": ds.get("description") or "",
                    "tables": tables, "sql": schema.strip()})
    return out


_BLOCKED_SQL_FUNCTIONS = frozenset({
    "printf", "format", "randomblob", "zeroblob", "hex", "quote", "char", "replace",
    "glob", "json_group_array", "json_group_object", "group_concat",
})
_MAX_CELL_CHARS = 100_000
_MAX_TOTAL_RESULT_CHARS = 1_000_000


def _allowed_action(action: int, *args: Any) -> int:
    recursive = getattr(sqlite3, "SQLITE_RECURSIVE", 33)
    if action == sqlite3.SQLITE_FUNCTION:
        func_name = str(args[1] if len(args) > 1 else (args[0] if args else "")).strip().lower()
        if func_name in _BLOCKED_SQL_FUNCTIONS:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_OK if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, recursive) else sqlite3.SQLITE_DENY


def run_query(dataset: Any = "school", sql: Any = "", *, max_rows: Any = DEFAULT_MAX_ROWS,
              timeout_ms: Any = DEFAULT_TIMEOUT_MS) -> Dict[str, Any]:
    """Execute one read-only SQL statement against a fresh copy of a bundled dataset."""
    name = str(dataset or "school").strip().lower()
    if name not in DATASETS:
        raise SqlError("unknown dataset; choose one of: %s" % ", ".join(DATASETS))
    query = str(sql or "").strip()
    if not query:
        raise SqlError("sql is required")
    if len(query) > MAX_SQL_CHARS:
        raise SqlError("sql is too long (max %d characters)" % MAX_SQL_CHARS)
    if isinstance(max_rows, bool):
        max_rows = DEFAULT_MAX_ROWS
    try:
        lim = max(1, min(int(max_rows if max_rows is not None else DEFAULT_MAX_ROWS), HARD_MAX_ROWS))
    except (TypeError, ValueError, OverflowError):
        lim = DEFAULT_MAX_ROWS
    if isinstance(timeout_ms, bool):
        timeout_ms = DEFAULT_TIMEOUT_MS
    try:
        budget_ms = max(50, min(int(timeout_ms if timeout_ms is not None else DEFAULT_TIMEOUT_MS), 5000))
    except (TypeError, ValueError, OverflowError):
        budget_ms = DEFAULT_TIMEOUT_MS
    ds = DATASETS[name]
    conn = sqlite3.connect(":memory:")
    deadline = time.time() + budget_ms / 1000.0
    timed_out = {"flag": False}

    def progress() -> int:
        if time.time() > deadline:
            timed_out["flag"] = True
            return 1
        return 0

    try:
        conn.executescript(str(ds.get("schema") or ""))
        conn.execute("PRAGMA query_only = ON")
        try:
            limit_length = getattr(sqlite3, "SQLITE_LIMIT_LENGTH", 0)
            if limit_length:
                conn.setlimit(limit_length, _MAX_CELL_CHARS * 2)
            limit_attach = getattr(sqlite3, "SQLITE_LIMIT_ATTACHED", 11)
            conn.setlimit(limit_attach, 0)
            limit_expr = getattr(sqlite3, "SQLITE_LIMIT_EXPR_DEPTH", 13)
            conn.setlimit(limit_expr, 100)
            limit_compound = getattr(sqlite3, "SQLITE_LIMIT_COMPOUND_SELECT", 4)
            conn.setlimit(limit_compound, 20)
        except Exception:
            pass
        conn.set_authorizer(_allowed_action)
        conn.set_progress_handler(progress, 1000)
        cur = conn.execute(query)
        if cur.description is None:
            raise SqlError("query returned no result set; only SELECT statements are allowed")
        cols = [str(d[0])[:200] for d in cur.description][:100]
        rows = cur.fetchmany(lim + 1)
        truncated = len(rows) > lim
        rows = rows[:lim]
        clean_rows = []
        used_chars = 0
        for r in rows:
            row = []
            for v in r:
                if isinstance(v, (bytes, bytearray)):
                    row.append("<blob>")
                elif v is None or isinstance(v, (int, float)):
                    if isinstance(v, float) and not math.isfinite(v):
                        raise SqlError("query produced a non-finite number")
                    row.append(v)
                else:
                    sval = str(v)
                    used_chars += len(sval)
                    if len(sval) > _MAX_CELL_CHARS or used_chars > _MAX_TOTAL_RESULT_CHARS:
                        raise SqlError("query result is too large; return fewer rows or shorter values")
                    row.append(sval)
            clean_rows.append(row)
        return {"ok": True, "dataset": name, "columns": cols, "rows": clean_rows,
                "row_count": len(clean_rows), "truncated": bool(truncated)}
    except SqlError:
        raise
    except sqlite3.DatabaseError as exc:
        if timed_out["flag"] or "interrupted" in str(exc).lower():
            raise SqlError("query timed out after %d ms" % budget_ms)
        msg = str(exc)
        if "not authorized" in msg.lower() or "readonly" in msg.lower() or "read-only" in msg.lower():
            raise SqlError("only read-only SELECT queries are allowed")
        raise SqlError("SQL error: " + msg[:240])
    finally:
        try:
            conn.set_progress_handler(None, 0)
        except Exception:
            pass
        conn.close()
