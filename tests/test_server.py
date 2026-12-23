"""End-to-end test: launches server.py over stdio (exactly like Claude does) against
a throwaway database, lists the tools and calls every one of them.

Run:  .venv\\Scripts\\python.exe tests\\test_server.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent
EXPECTED_TOOLS = {
    "get_all_employees",
    "get_employees_by_department",
    "get_employee_by_id",
    "filter_employees_by_salary",
    "create_employee",
    "update_employee",
    "list_departments",
}

failures: list[str] = []


def check(cond: bool, label: str) -> None:
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        failures.append(label)


async def call(session: ClientSession, name: str, args: dict | None = None):
    res = await session.call_tool(name, args or {})
    text = res.content[0].text if res.content else ""
    data = res.structuredContent if not res.isError else None
    if data is not None and set(data) == {"result"}:
        data = data["result"]
    return res.isError, data, text


async def read(session: ClientSession, uri: str):
    """Return (is_error, parsed_json_or_error_text)."""
    try:
        res = await session.read_resource(uri)
    except Exception as exc:  # resource errors come back as JSON-RPC errors
        return True, str(exc)
    return False, json.loads(res.contents[0].text)


async def test_resources(session: ClientSession) -> None:
    static = {str(r.uri) for r in (await session.list_resources()).resources}
    check(static == {"employees://all", "employees://departments", "employees://salary-stats"},
          f"static resources listed: {sorted(static)}")
    templates = {t.uriTemplate for t in (await session.list_resource_templates()).resourceTemplates}
    check(templates == {"employees://employee/{employee_id}", "employees://department/{department}"},
          f"resource templates listed: {sorted(templates)}")

    err, data = await read(session, "employees://all")
    check(not err and data["count"] == 13, "read employees://all (12 seeded + 1 created)")
    err, data = await read(session, "employees://departments")
    check(not err and data["count"] == 5, "read employees://departments")
    err, data = await read(session, "employees://salary-stats")
    eng = next(d for d in data["departments"] if d["department"] == "Engineering") if not err else {}
    check(not err and eng.get("max_salary") == 120000 and eng.get("employee_count") == 4, "read salary-stats")
    err, data = await read(session, "employees://employee/2")
    check(not err and data["name"] == "Karim Ahmed", "read employees://employee/2")
    err, text = await read(session, "employees://employee/999")
    check(err, f"missing employee resource -> error ({text[:60]})")
    err, text = await read(session, "employees://employee/abc")
    check(err, f"non-numeric employee id -> error ({text[:60]})")
    err, data = await read(session, "employees://department/engineering")
    check(not err and data["department"] == "Engineering" and data["count"] == 4, "read department resource")
    err, data = await read(session, "employees://department/Human%20Resources")
    check(not err and data.get("department") == "Human Resources", f"department with space (%20) {str(data)[:60]}")
    err, text = await read(session, "employees://department/Legal")
    check(err, f"unknown department resource -> error ({text[:60]})")


async def get_prompt(session: ClientSession, name: str, args: dict | None = None):
    try:
        res = await session.get_prompt(name, args or {})
    except Exception as exc:
        return True, str(exc)
    return False, res.messages[0].content.text


async def test_prompts(session: ClientSession) -> None:
    prompts = {p.name: p for p in (await session.list_prompts()).prompts}
    check(set(prompts) == {"salary_report", "department_summary", "onboard_employee", "compare_departments"},
          f"prompts listed: {sorted(prompts)}")
    check(all(p.description for p in prompts.values()), "every prompt has a description")
    onboard_args = {a.name: a.required for a in prompts["onboard_employee"].arguments or []}
    check(onboard_args == {"name": True, "email": True, "department": True, "salary": True}, f"onboard args {onboard_args}")

    err, text = await get_prompt(session, "salary_report")
    check(not err and "Engineering" in text and "120000" in text, "salary_report embeds stats")
    err, text = await get_prompt(session, "department_summary", {"department": "finance"})
    check(not err and "Finance department" in text and "Mahmud Hossain" in text, "department_summary")
    err, text = await get_prompt(session, "department_summary", {"department": "Legal"})
    check(err and "Available departments" in text, f"department_summary unknown dept -> real error ({text[:60]})")
    err, text = await get_prompt(session, "onboard_employee",
                                 {"name": "Jamal", "email": "jamal@example.com", "department": "Finance", "salary": "70000"})
    check(not err and "create_employee" in text and "confirm" in text, "onboard_employee")
    err, text = await get_prompt(session, "compare_departments", {"department_a": "Engineering", "department_b": "sales"})
    check(not err and "Engineering" in text and "Sales" in text, "compare_departments")
    err, text = await get_prompt(session, "compare_departments", {"department_a": "Sales", "department_b": "sales"})
    check(err and "two different" in text, f"compare same department -> real error ({text[:60]})")
    err, text = await get_prompt(session, "department_summary", {})
    check(err, f"missing required prompt argument -> error ({text[:60]})")


async def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "EMPLOYEE_DB_PATH": str(Path(tmp) / "test.db")}
        # Launch from a different cwd to prove the server doesn't depend on it.
        params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")], env=env, cwd=tmp)
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()

            tools = {t.name: t for t in (await session.list_tools()).tools}
            check(EXPECTED_TOOLS <= tools.keys(), f"tools listed: {sorted(tools)}")
            check(all(t.description for t in tools.values()), "every tool has a description")
            # (readOnlyHint, destructiveHint, idempotentHint, openWorldHint) as the client receives them
            expected_hints = {name: (True, False, True, False) for name in EXPECTED_TOOLS}
            expected_hints["create_employee"] = (False, False, False, False)
            expected_hints["update_employee"] = (False, True, True, False)
            hints = {name: (a.readOnlyHint, a.destructiveHint, a.idempotentHint, a.openWorldHint)
                     for name, t in tools.items() if (a := t.annotations)}
            check(hints == expected_hints, "safety hints reach the client for every tool")

            err, data, _ = await call(session, "get_all_employees")
            check(not err and data["count"] == 12, "get_all_employees returns 12 seeded employees")

            err, data, _ = await call(session, "get_employees_by_department", {"department": "engineering"})
            check(not err and data["count"] == 4 and data["department"] == "Engineering", "department lookup is case-insensitive")
            err, _, text = await call(session, "get_employees_by_department", {"department": "Legal"})
            check(err and "Available departments" in text, "unknown department -> helpful error")

            err, data, _ = await call(session, "get_employee_by_id", {"employee_id": 2})
            check(not err and data["name"] == "Karim Ahmed", "get_employee_by_id(2)")
            err, _, text = await call(session, "get_employee_by_id", {"employee_id": 999})
            check(err and "No employee" in text, "missing id -> error")
            err, _, _ = await call(session, "get_employee_by_id", {"employee_id": 0})
            check(err, "id 0 rejected by schema")

            err, data, _ = await call(session, "filter_employees_by_salary", {"min_salary": 90000})
            check(not err and data["count"] == 3 and data["employees"][0]["salary"] == 120000, "min_salary filter, sorted desc")
            err, data, _ = await call(session, "filter_employees_by_salary", {"min_salary": 60000, "max_salary": 70000})
            check(not err and all(60000 <= e["salary"] <= 70000 for e in data["employees"]) and data["count"] == 3, "range filter")
            err, _, _ = await call(session, "filter_employees_by_salary", {"min_salary": 9, "max_salary": 1})
            check(err, "min > max rejected")
            err, _, _ = await call(session, "filter_employees_by_salary", {})
            check(err, "no bounds rejected")

            new = {"name": "Test User", "email": "test.user@example.com", "department": "finance", "salary": 70000}
            err, data, text = await call(session, "create_employee", new)
            check(not err and data["employee"]["id"] == 13 and data["employee"]["department"] == "Finance", f"create_employee {text[:80]}")
            err, _, text = await call(session, "create_employee", new)
            check(err and "already exists" in text, "duplicate email rejected")
            err, _, _ = await call(session, "create_employee", {**new, "email": "x@y.com", "department": "Nope"})
            check(err, "create with unknown department rejected")
            err, _, _ = await call(session, "create_employee", {**new, "email": "z@y.com", "salary": -5})
            check(err, "negative salary rejected")
            err, _, _ = await call(session, "create_employee", {**new, "email": "w@y.com", "hire_date": "05/01/2024"})
            check(err, "bad hire_date rejected")
            err, _, _ = await call(session, "create_employee", {**new, "email": "a@b"})
            check(err, "invalid email rejected")

            err, data, text = await call(session, "update_employee", {"employee_id": 13, "salary": 75000, "department": "Sales"})
            check(not err and data["employee"]["salary"] == 75000 and data["employee"]["department"] == "Sales"
                  and set(data["changes"]) == {"salary", "department"}, f"update salary+dept {text[:80]}")
            err, data, _ = await call(session, "update_employee", {"employee_id": 13, "name": "Renamed User"})
            check(not err and data["employee"]["name"] == "Renamed User", "update name")
            err, _, _ = await call(session, "update_employee", {"employee_id": 13})
            check(err, "update with no fields rejected")
            err, _, _ = await call(session, "update_employee", {"employee_id": 999, "salary": 1})
            check(err, "update missing id rejected")

            err, data, _ = await call(session, "list_departments")
            check(not err and data["count"] == 5, "list_departments")
            await test_resources(session)
            await test_prompts(session)

    print(f"\n{'ALL TESTS PASSED' if not failures else f'{len(failures)} FAILED: {failures}'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    asyncio.run(main())
