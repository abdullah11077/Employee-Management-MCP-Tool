"""Employee Management MCP server.

Run with:  python server.py        (stdio transport, used by Claude Desktop / Claude Code)

All logging goes to stderr: stdout is reserved for the MCP protocol.
"""

from __future__ import annotations

import json
import logging
import sys
from typing import Annotated, Any
from urllib.parse import unquote

from pydantic import Field

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ResourceError, ToolError
from mcp.types import ToolAnnotations

import database as db

logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("employee-mcp")

mcp = FastMCP(
    name="employee-management",
    instructions=(
        "Tools for reading and managing employee records stored in a local SQLite database. "
        "Use list_departments to see valid department names before creating or moving employees. "
        "Resources (employees://...) expose the same data read-only; prompts provide ready-made "
        "reports and an onboarding checklist."
    ),
)

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
UPDATE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False)

EmployeeId = Annotated[int, Field(description="The employee's numeric ID.", ge=1)]


def _run(fn, *args, **kwargs):
    """Call a database function, turning validation/DB errors into clean tool errors."""
    try:
        return fn(*args, **kwargs)
    except db.ValidationError as exc:
        raise ToolError(str(exc)) from None
    except Exception as exc:  # unexpected: log full trace to stderr, return a short message
        log.exception("Database error")
        raise ToolError(f"Database error: {exc}") from None


@mcp.tool(title="Get All Employees", annotations=READ_ONLY)
def get_all_employees() -> dict[str, Any]:
    """Get information about every employee: id, name, email, department, salary and hire date."""
    employees = _run(db.get_all_employees)
    return {"count": len(employees), "employees": employees}


@mcp.tool(title="Get Employees by Department", annotations=READ_ONLY)
def get_employees_by_department(
    department: Annotated[str, Field(description="Department name, e.g. 'Engineering' (case-insensitive).")],
) -> dict[str, Any]:
    """Get all employees who work in the given department."""
    name, employees = _run(db.get_employees_by_department, department)
    return {"department": name, "count": len(employees), "employees": employees}


@mcp.tool(title="Get Employee by ID", annotations=READ_ONLY)
def get_employee_by_id(employee_id: EmployeeId) -> dict[str, Any]:
    """Get the full record of one employee by their employee ID."""
    employee = _run(db.get_employee, employee_id)
    if employee is None:
        raise ToolError(f"No employee found with id {employee_id}.")
    return employee


@mcp.tool(title="Filter Employees by Salary", annotations=READ_ONLY)
def filter_employees_by_salary(
    min_salary: Annotated[float | None, Field(description="Minimum salary (inclusive). Omit for no lower bound.", ge=0)] = None,
    max_salary: Annotated[float | None, Field(description="Maximum salary (inclusive). Omit for no upper bound.", ge=0)] = None,
) -> dict[str, Any]:
    """Find employees whose salary is within a range. Give min_salary, max_salary, or both.
    Results are sorted from highest to lowest salary."""
    if min_salary is None and max_salary is None:
        raise ToolError("Provide min_salary, max_salary, or both.")
    if min_salary is not None and max_salary is not None and min_salary > max_salary:
        raise ToolError(f"min_salary ({min_salary}) cannot be greater than max_salary ({max_salary}).")
    employees = _run(db.filter_by_salary, min_salary, max_salary)
    return {"min_salary": min_salary, "max_salary": max_salary, "count": len(employees), "employees": employees}


@mcp.tool(title="Create Employee", annotations=WRITE)
def create_employee(
    name: Annotated[str, Field(description="Full name of the employee.", min_length=1)],
    email: Annotated[str, Field(description="Work email address; must be unique.")],
    department: Annotated[str, Field(description="Existing department name, e.g. 'Finance'.")],
    salary: Annotated[float, Field(description="Annual salary; zero or greater.", ge=0)],
    hire_date: Annotated[str | None, Field(description="Hire date as YYYY-MM-DD. Defaults to today.")] = None,
) -> dict[str, Any]:
    """Create a new employee record and return it with its new employee ID."""
    employee = _run(db.create_employee, name, email, department, salary, hire_date)
    log.info("Created employee %s", employee["id"])
    return {"message": f"Employee created with id {employee['id']}.", "employee": employee}


@mcp.tool(title="Update Employee", annotations=UPDATE)
def update_employee(
    employee_id: EmployeeId,
    name: Annotated[str | None, Field(description="New full name. Omit to keep the current name.")] = None,
    department: Annotated[str | None, Field(description="New department name. Omit to keep the current department.")] = None,
    salary: Annotated[float | None, Field(description="New salary. Omit to keep the current salary.", ge=0)] = None,
) -> dict[str, Any]:
    """Update an existing employee's name, department and/or salary by employee ID.
    Only the fields you provide are changed."""
    before, after = _run(db.update_employee, employee_id, name, department, salary)
    changes = {k: {"from": before[k], "to": after[k]} for k in ("name", "department", "salary") if before[k] != after[k]}
    log.info("Updated employee %s: %s", employee_id, changes)
    return {"message": f"Employee {employee_id} updated.", "changes": changes, "employee": after}


@mcp.tool(title="List Departments", annotations=READ_ONLY)
def list_departments() -> dict[str, Any]:
    """List all departments with their location and number of employees."""
    departments = _run(db.list_departments)
    return {"count": len(departments), "departments": departments}


# ---------------------------------------------------------------------------
# Resources: read-only data the user can attach to a conversation as context.
# ---------------------------------------------------------------------------

def _json(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False)


def _resource_call(fn, *args):
    """Like _run, but raises ResourceError so clients get a proper 'resource not found'."""
    try:
        return fn(*args)
    except db.ValidationError as exc:
        raise ResourceError(str(exc)) from None
    except Exception as exc:
        log.exception("Database error")
        raise ResourceError(f"Database error: {exc}") from None


@mcp.resource("employees://all", name="all_employees", title="All Employees",
              description="Every employee record as JSON.", mime_type="application/json")
def all_employees_resource() -> str:
    employees = _resource_call(db.get_all_employees)
    return _json({"count": len(employees), "employees": employees})


@mcp.resource("employees://departments", name="departments", title="Departments",
              description="All departments with location and headcount, as JSON.", mime_type="application/json")
def departments_resource() -> str:
    departments = _resource_call(db.list_departments)
    return _json({"count": len(departments), "departments": departments})


@mcp.resource("employees://salary-stats", name="salary_stats", title="Salary Statistics",
              description="Headcount and min / average / max / total salary per department, as JSON.",
              mime_type="application/json")
def salary_stats_resource() -> str:
    return _json({"departments": _resource_call(db.salary_stats_by_department)})


@mcp.resource("employees://employee/{employee_id}", name="employee_by_id", title="Employee by ID",
              description="One employee's record, e.g. employees://employee/3", mime_type="application/json")
def employee_resource(employee_id: str) -> str:
    if not employee_id.isdigit() or int(employee_id) < 1:
        raise ResourceError(f"Employee id must be a positive whole number, got '{employee_id}'.")
    employee = _resource_call(db.get_employee, int(employee_id))
    if employee is None:
        raise ResourceError(f"No employee found with id {employee_id}.")
    return _json(employee)


@mcp.resource("employees://department/{department}", name="employees_by_department",
              title="Employees by Department",
              description="Employees of one department, e.g. employees://department/Engineering "
                          "(use %20 for spaces: employees://department/Human%20Resources).",
              mime_type="application/json")
def department_resource(department: str) -> str:
    name, employees = _resource_call(db.get_employees_by_department, unquote(department))
    return _json({"department": name, "count": len(employees), "employees": employees})


# ---------------------------------------------------------------------------
# Prompts: ready-made templates the user picks from a menu / slash command.
# They embed current data and tell Claude which tools to use. They never
# change data themselves.
# ---------------------------------------------------------------------------

def _prompt_error(message: str) -> ValueError:
    # FastMCP 1.x wraps any exception raised while rendering a prompt as
    # "Error rendering prompt <name>: <message>", so the real reason is preserved.
    return ValueError(message)


def _prompt_call(fn, *args):
    try:
        return fn(*args)
    except db.ValidationError as exc:
        raise _prompt_error(str(exc)) from None


@mcp.prompt(name="salary_report", title="Salary Report")
def salary_report() -> str:
    """Write a salary report for the whole company, broken down by department."""
    stats = _prompt_call(db.salary_stats_by_department)
    return (
        "Write a concise salary report for the company using the data below.\n"
        "Include: a table per department (headcount, lowest, average, highest and total salary), "
        "the company-wide totals and average, which departments pay the most and least, "
        "and any notable gaps or outliers. If you need individual records, use the "
        "filter_employees_by_salary or get_employees_by_department tools.\n\n"
        f"Salary statistics by department:\n```json\n{_json(stats)}\n```"
    )


@mcp.prompt(name="department_summary", title="Department Summary")
def department_summary(
    department: Annotated[str, Field(description="Department name, e.g. Engineering")],
) -> str:
    """Summarise one department: its staff, salaries and tenure."""
    name, employees = _prompt_call(db.get_employees_by_department, department)
    return (
        f"Give me a short summary of the {name} department using the data below: "
        "headcount, everyone's role-relevant details (name, email, hire date), salary range and "
        "average, and the longest- and most recently-hired people. Present the staff as a table.\n\n"
        f"{name} employees:\n```json\n{_json(employees)}\n```"
    )


@mcp.prompt(name="onboard_employee", title="Onboard New Employee")
def onboard_employee(
    name: Annotated[str, Field(description="Full name of the new employee")],
    email: Annotated[str, Field(description="Work email address")],
    department: Annotated[str, Field(description="Department to join, e.g. Finance")],
    salary: Annotated[str, Field(description="Annual salary, e.g. 70000")],
) -> str:
    """Guide Claude through checking and creating a new employee record."""
    departments = ", ".join(d["name"] for d in _prompt_call(db.list_departments))
    return (
        "I want to add a new employee with these details:\n"
        f"- Name: {name}\n- Email: {email}\n- Department: {department}\n- Salary: {salary}\n\n"
        "Before creating anything:\n"
        f"1. Check the department is one of: {departments}. If not, ask me which one I meant.\n"
        "2. Check the salary is a valid non-negative number and the email looks valid.\n"
        "3. Show me the details you are about to save and wait for my confirmation.\n"
        "After I confirm, call the create_employee tool, then show me the new employee's record and ID."
    )


@mcp.prompt(name="compare_departments", title="Compare Departments")
def compare_departments(
    department_a: Annotated[str, Field(description="First department, e.g. Engineering")],
    department_b: Annotated[str, Field(description="Second department, e.g. Sales")],
) -> str:
    """Compare headcount and pay between two departments."""
    name_a, emps_a = _prompt_call(db.get_employees_by_department, department_a)
    name_b, emps_b = _prompt_call(db.get_employees_by_department, department_b)
    if name_a == name_b:
        raise _prompt_error("Choose two different departments to compare.")
    stats = {s["department"]: s for s in _prompt_call(db.salary_stats_by_department)}
    return (
        f"Compare the {name_a} and {name_b} departments using the data below. Cover headcount, "
        "lowest / average / highest / total salary, and how experienced each team is (hire dates). "
        "Finish with a short table and two or three key takeaways.\n\n"
        f"{name_a} statistics:\n```json\n{_json(stats[name_a])}\n```\n"
        f"{name_a} employees:\n```json\n{_json(emps_a)}\n```\n\n"
        f"{name_b} statistics:\n```json\n{_json(stats[name_b])}\n```\n"
        f"{name_b} employees:\n```json\n{_json(emps_b)}\n```"
    )


def main() -> None:
    db.init_db()
    log.info("Employee Management MCP server starting (db: %s)", db.DB_PATH)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
