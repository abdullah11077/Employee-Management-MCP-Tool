"""SQLite database layer for the Employee Management MCP server.

Tables
------
departments(id, name UNIQUE, location)
employees(id, name, email UNIQUE, department_id -> departments.id, salary, hire_date)

The database file lives next to this module (``employees.db``) so it is found
no matter which working directory Claude launches the server from.
"""

from __future__ import annotations

import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any, Iterator

DB_PATH = Path(os.environ.get("EMPLOYEE_DB_PATH", Path(__file__).resolve().parent / "employees.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS departments (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name     TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    location TEXT
);

CREATE TABLE IF NOT EXISTS employees (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT    NOT NULL,
    email         TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    department_id INTEGER NOT NULL REFERENCES departments(id),
    salary        REAL    NOT NULL CHECK (salary >= 0),
    hire_date     TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_employees_department ON employees(department_id);
CREATE INDEX IF NOT EXISTS idx_employees_salary     ON employees(salary);
"""

SEED_DEPARTMENTS = [
    ("Engineering", "Dhaka"),
    ("Human Resources", "Dhaka"),
    ("Finance", "Chattogram"),
    ("Marketing", "Dhaka"),
    ("Sales", "Sylhet"),
]

SEED_EMPLOYEES = [
    # name, email, department, salary, hire_date
    ("Rahim Uddin", "rahim.uddin@example.com", "Engineering", 95000, "2021-03-15"),
    ("Karim Ahmed", "karim.ahmed@example.com", "Engineering", 120000, "2019-07-01"),
    ("Nusrat Jahan", "nusrat.jahan@example.com", "Engineering", 78000, "2023-01-10"),
    ("Tanvir Hasan", "tanvir.hasan@example.com", "Engineering", 105000, "2020-11-23"),
    ("Farzana Akter", "farzana.akter@example.com", "Human Resources", 65000, "2022-05-02"),
    ("Sadia Islam", "sadia.islam@example.com", "Human Resources", 58000, "2024-02-19"),
    ("Mahmud Hossain", "mahmud.hossain@example.com", "Finance", 88000, "2018-09-12"),
    ("Ayesha Siddiqua", "ayesha.siddiqua@example.com", "Finance", 72000, "2021-08-30"),
    ("Imran Khan", "imran.khan@example.com", "Marketing", 67000, "2022-10-05"),
    ("Sharmin Sultana", "sharmin.sultana@example.com", "Marketing", 81000, "2020-04-14"),
    ("Rafiq Chowdhury", "rafiq.chowdhury@example.com", "Sales", 54000, "2023-06-21"),
    ("Mitu Rahman", "mitu.rahman@example.com", "Sales", 61000, "2022-12-01"),
]

EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}")


class ValidationError(ValueError):
    """Raised for bad input that should be reported back to the caller."""


EMPLOYEE_SELECT = """
SELECT e.id, e.name, e.email, d.name AS department, e.salary, e.hire_date
FROM employees e
JOIN departments d ON d.id = e.department_id
"""


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    """Open a connection, commit on success, roll back on error, always close."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Create tables and insert sample data if the database is empty."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with get_connection() as conn:
        conn.executescript(SCHEMA)
        if conn.execute("SELECT COUNT(*) FROM departments").fetchone()[0] == 0:
            conn.executemany("INSERT INTO departments (name, location) VALUES (?, ?)", SEED_DEPARTMENTS)
        if conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0] == 0:
            for name, email, dept, salary, hired in SEED_EMPLOYEES:
                dept_id = conn.execute("SELECT id FROM departments WHERE name = ?", (dept,)).fetchone()[0]
                conn.execute(
                    "INSERT INTO employees (name, email, department_id, salary, hire_date) VALUES (?, ?, ?, ?, ?)",
                    (name, email, dept_id, salary, hired),
                )


def _rows(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Departments
# ---------------------------------------------------------------------------

def list_departments() -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT d.id, d.name, d.location, COUNT(e.id) AS employee_count
            FROM departments d LEFT JOIN employees e ON e.department_id = d.id
            GROUP BY d.id ORDER BY d.name
            """
        ).fetchall()
    return _rows(rows)


def salary_stats_by_department() -> list[dict[str, Any]]:
    """Headcount and min / avg / max / total salary per department (empty departments included)."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT d.name AS department,
                   COUNT(e.id)                 AS employee_count,
                   MIN(e.salary)               AS min_salary,
                   ROUND(AVG(e.salary), 2)     AS avg_salary,
                   MAX(e.salary)               AS max_salary,
                   COALESCE(SUM(e.salary), 0)  AS total_salary
            FROM departments d LEFT JOIN employees e ON e.department_id = d.id
            GROUP BY d.id ORDER BY d.name
            """
        ).fetchall()
    return _rows(rows)


def find_department(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    """Case-insensitive department lookup by name."""
    return conn.execute("SELECT id, name FROM departments WHERE name = ? COLLATE NOCASE", (name.strip(),)).fetchone()


# ---------------------------------------------------------------------------
# Employees
# ---------------------------------------------------------------------------

def get_all_employees() -> list[dict[str, Any]]:
    with get_connection() as conn:
        return _rows(conn.execute(EMPLOYEE_SELECT + " ORDER BY e.id").fetchall())


def get_employee(employee_id: int) -> dict[str, Any] | None:
    with get_connection() as conn:
        row = conn.execute(EMPLOYEE_SELECT + " WHERE e.id = ?", (employee_id,)).fetchone()
    return dict(row) if row else None


def get_employees_by_department(department: str) -> tuple[str, list[dict[str, Any]]]:
    """Return (canonical department name, employees). Raises ValidationError if it does not exist."""
    with get_connection() as conn:
        dept = find_department(conn, department)
        if dept is None:
            raise ValidationError(_unknown_department_msg(conn, department))
        rows = conn.execute(EMPLOYEE_SELECT + " WHERE e.department_id = ? ORDER BY e.id", (dept["id"],)).fetchall()
    return dept["name"], _rows(rows)


def filter_by_salary(min_salary: float | None, max_salary: float | None) -> list[dict[str, Any]]:
    clauses, params = [], []
    if min_salary is not None:
        clauses.append("e.salary >= ?")
        params.append(min_salary)
    if max_salary is not None:
        clauses.append("e.salary <= ?")
        params.append(max_salary)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    with get_connection() as conn:
        return _rows(conn.execute(EMPLOYEE_SELECT + where + " ORDER BY e.salary DESC, e.id", params).fetchall())


def create_employee(name: str, email: str, department: str, salary: float, hire_date: str | None) -> dict[str, Any]:
    name, email = name.strip(), email.strip()
    if not name:
        raise ValidationError("Name must not be empty.")
    if not EMAIL_RE.fullmatch(email):
        raise ValidationError(f"'{email}' is not a valid email address.")
    if salary < 0:
        raise ValidationError("Salary must be zero or greater.")
    hire_date = _validate_date(hire_date) if hire_date else date.today().isoformat()

    with get_connection() as conn:
        dept = find_department(conn, department)
        if dept is None:
            raise ValidationError(_unknown_department_msg(conn, department))
        if conn.execute("SELECT 1 FROM employees WHERE email = ? COLLATE NOCASE", (email,)).fetchone():
            raise ValidationError(f"An employee with email '{email}' already exists.")
        cur = conn.execute(
            "INSERT INTO employees (name, email, department_id, salary, hire_date) VALUES (?, ?, ?, ?, ?)",
            (name, email, dept["id"], salary, hire_date),
        )
        new_id = cur.lastrowid
        row = conn.execute(EMPLOYEE_SELECT + " WHERE e.id = ?", (new_id,)).fetchone()
    return dict(row)


def update_employee(
    employee_id: int,
    name: str | None = None,
    department: str | None = None,
    salary: float | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Update name / department / salary. Returns (before, after)."""
    if name is None and department is None and salary is None:
        raise ValidationError("Provide at least one of: name, department, salary.")

    with get_connection() as conn:
        before = conn.execute(EMPLOYEE_SELECT + " WHERE e.id = ?", (employee_id,)).fetchone()
        if before is None:
            raise ValidationError(f"No employee found with id {employee_id}.")

        sets, params = [], []
        if name is not None:
            if not name.strip():
                raise ValidationError("Name must not be empty.")
            sets.append("name = ?")
            params.append(name.strip())
        if department is not None:
            dept = find_department(conn, department)
            if dept is None:
                raise ValidationError(_unknown_department_msg(conn, department))
            sets.append("department_id = ?")
            params.append(dept["id"])
        if salary is not None:
            if salary < 0:
                raise ValidationError("Salary must be zero or greater.")
            sets.append("salary = ?")
            params.append(salary)

        conn.execute(f"UPDATE employees SET {', '.join(sets)} WHERE id = ?", (*params, employee_id))
        after = conn.execute(EMPLOYEE_SELECT + " WHERE e.id = ?", (employee_id,)).fetchone()
    return dict(before), dict(after)


def _validate_date(value: str) -> str:
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise ValidationError(f"hire_date '{value}' must be in YYYY-MM-DD format.") from None


def _unknown_department_msg(conn: sqlite3.Connection, department: str) -> str:
    names = [r[0] for r in conn.execute("SELECT name FROM departments ORDER BY name")]
    return f"Department '{department}' does not exist. Available departments: {', '.join(names)}."


if __name__ == "__main__":
    init_db()
    print(f"Database ready at {DB_PATH}")
    for d in list_departments():
        print(f"  {d['name']:<16} {d['location']:<11} {d['employee_count']} employees")
