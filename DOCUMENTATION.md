# Employee Management MCP Server: Code Documentation

This guide explains every part of the project, line by line, and when you would use each piece.
It is written for the **mcp 1.x** SDK (`from mcp.server.fastmcp import FastMCP`).

---

## 1. The big picture

### What is MCP?
**Model Context Protocol (MCP)** is a standard way for an AI app (Claude Desktop, Claude Code) to talk to your program.
Your program is the **MCP server**. It tells Claude three kinds of things:

| Concept | Who triggers it | What it is | In this project |
|---|---|---|---|
| **Tool** | Claude decides to call it | A function Claude can run (read or change data) | `get_all_employees`, `create_employee`, ... |
| **Resource** | You attach it as context | Read-only data identified by a URI | `employees://all`, `employees://employee/3` |
| **Prompt** | You pick it from a menu | A ready-made instruction template | `salary_report`, `onboard_employee` |

### How the pieces connect

```
 You  <->  Claude  <->  (stdio: JSON messages)  <->  server.py  <->  database.py  <->  employees.db
                                                    (MCP layer)      (SQL layer)       (SQLite file)
```

- **server.py**: the MCP layer. It declares tools, resources and prompts, and turns errors into clean messages.
- **database.py**: the data layer. It holds all SQL and validation, and knows nothing about MCP.
- **employees.db**: the SQLite file, created automatically on first run.
- **tests/test_server.py**: starts the real server and checks every tool, resource and prompt.
- **requirements.txt**: `mcp[cli]>=1.2,<2` (keeps you on 1.x).

**Why split into two files?** `database.py` can be tested and reused without MCP. `server.py` stays short because it only describes the MCP interface.

### stdio transport (important)
The server talks to Claude through **stdin/stdout**. That means:
- Never use `print()` in server code. It would corrupt the protocol messages.
- All logging goes to **stderr** (see `logging.basicConfig(stream=sys.stderr ...)`).

---

## 2. database.py, line by line

### Lines 1-10: module docstring
Describes the two tables. The `employees.db` file sits next to the module, so the server works no matter which folder Claude starts it from.

### Lines 12-20: imports
| Import | Why |
|---|---|
| `from __future__ import annotations` | Type hints are stored as text, so newer syntax like `str \| None` is safe |
| `os` | Read the optional `EMPLOYEE_DB_PATH` environment variable |
| `re` | Regular expression for email checking |
| `sqlite3` | Built-in SQLite database driver |
| `contextmanager` | Lets `get_connection()` be used with `with ...:` |
| `date` | Today's date and date validation |
| `Path` | Safe file-path handling |
| `Any, Iterator` | Type hints only |

### Line 22: `DB_PATH`
```python
DB_PATH = Path(os.environ.get("EMPLOYEE_DB_PATH", Path(__file__).resolve().parent / "employees.db"))
```
- `__file__` is this file's location. `.resolve().parent` is its folder.
- If the environment variable `EMPLOYEE_DB_PATH` is set, use it. Otherwise use `employees.db` next to the code.
- The tests use the variable to point at a throwaway database.

### Lines 24-42: `SCHEMA` (table definitions)
- `CREATE TABLE IF NOT EXISTS`: safe to run on every start.
- **departments**: `id` (auto-numbered primary key), `name` (required, unique, `COLLATE NOCASE` means "Sales" equals "sales"), `location`.
- **employees**: `id`, `name`, `email` (unique, case-insensitive), `department_id` (a foreign key to `departments.id`), `salary` (`CHECK (salary >= 0)` means the database itself refuses negatives), `hire_date` (stored as text `YYYY-MM-DD`).
- Two **indexes** (`idx_employees_department`, `idx_employees_salary`) make filtering by department and salary faster.

### Lines 44-66: seed data
`SEED_DEPARTMENTS` (5 rows) and `SEED_EMPLOYEES` (12 rows). They are only inserted when the tables are empty (see `init_db`). Each employee names its department as text, and `init_db` converts that to an ID.

### Line 68: `EMAIL_RE`
`[^@\s]+@[^@\s]+\.[A-Za-z]{2,}`: some characters, one `@`, some characters, a dot, then at least 2 letters. It is a simple sanity check, not a full email validator.

### Lines 71-72: `ValidationError`
```python
class ValidationError(ValueError):
```
A custom error for "the caller gave bad input" (unknown department, bad date, ...). `server.py` catches this specific class and shows its message to Claude. Any other exception is treated as an unexpected bug.

### Lines 75-79: `EMPLOYEE_SELECT`
The shared SQL start for reading employees. It **JOINs** `departments` so results show the department *name* (not the numeric ID). Other functions append `WHERE ...` / `ORDER BY ...` to it, which avoids repeating the query.

### Lines 82-95: `get_connection()`
```python
@contextmanager
def get_connection():
    conn = sqlite3.connect(DB_PATH)       # open the file
    conn.row_factory = sqlite3.Row        # rows behave like dicts (row["name"])
    conn.execute("PRAGMA foreign_keys = ON")  # SQLite ignores foreign keys unless you turn them on
    try:
        yield conn                        # your `with` block runs here
        conn.commit()                     # no error: save changes
    except Exception:
        conn.rollback()                   # error: undo changes
        raise                             # and pass the error upward
    finally:
        conn.close()                      # always close
```
Every database function uses `with get_connection() as conn:`, so saving, undoing and closing are never forgotten.

### Lines 98-111: `init_db()`
1. Create the folder for the DB file if needed.
2. Run `SCHEMA` (`executescript` runs several statements).
3. If `departments` is empty, insert the seed departments (`executemany` runs the same insert for each tuple; `?` placeholders are filled safely).
4. If `employees` is empty, for each seed employee look up the department ID by name and insert the row.

### Lines 114-115: `_rows()`
Converts a list of `sqlite3.Row` into plain `dict`s, because dicts can be turned into JSON. The leading underscore means "internal helper".

### Lines 122-131: `list_departments()`
`LEFT JOIN` + `COUNT(e.id)` + `GROUP BY` gives each department with its employee count. `LEFT JOIN` keeps departments that have zero employees.

### Lines 134-149: `salary_stats_by_department()`
Per department: headcount, `MIN`, `AVG` (rounded to 2 decimals), `MAX` and total salary. `COALESCE(SUM(...), 0)` turns "no employees" (NULL) into 0. Used by the salary prompt and the `employees://salary-stats` resource.

### Lines 152-154: `find_department(conn, name)`
Looks up a department ID/name, ignoring case and surrounding spaces (`name.strip()`). It receives an **open connection** so callers can do several steps in one transaction. Returns `None` if not found.

### Lines 161-163: `get_all_employees()`
All employees ordered by ID.

### Lines 166-169: `get_employee(employee_id)`
One employee, or `None` if the ID does not exist. The server decides what to do with `None`.

### Lines 172-179: `get_employees_by_department(department)`
1. Find the department (case-insensitive).
2. If missing, raise `ValidationError` with a helpful list of valid names.
3. Return `(official_name, employees)`. The official name fixes casing, so "engineering" becomes "Engineering".

### Lines 182-192: `filter_by_salary(min, max)`
Builds the `WHERE` clause only from the limits you gave:
- Each condition is added to `clauses`, and its value to `params`.
- `" AND ".join(clauses)` combines them.
- Values go through `?` placeholders (never pasted into the SQL), which **prevents SQL injection**.
- Sorted highest salary first.

### Lines 195-217: `create_employee(...)`
1. **Clean and validate**: trim name/email, reject empty name, bad email, negative salary.
2. **Date**: use the given date (validated) or today's date.
3. **Inside a transaction**: check the department exists, check the email is not already used, then `INSERT`.
4. `cur.lastrowid` is the new ID. Read the row back (with the department name) and return it.

### Lines 220-255: `update_employee(...)`
1. Refuse if no field was provided.
2. Read the **before** row; error if the ID does not exist.
3. Build the `UPDATE` dynamically: only fields you supplied are added to `sets`/`params` (with the same validation as create).
4. Run `UPDATE employees SET name = ?, salary = ? ... WHERE id = ?`. The `f"..."` only inserts column names written in this code, never user input, so it is safe.
5. Read the **after** row and return `(before, after)`. The server uses the pair to report exactly what changed.

### Lines 258-262: `_validate_date`
`date.fromisoformat` accepts only `YYYY-MM-DD` (and real dates, so `2024-02-31` fails). On failure it raises a friendly `ValidationError`. `from None` hides the confusing internal error.

### Lines 265-267: `_unknown_department_msg`
Builds "Department 'X' does not exist. Available departments: ..." so Claude can correct itself.

### Lines 270-274: `if __name__ == "__main__":`
Runs only when you execute `python database.py` directly. It creates the DB and prints a department summary. Handy for a quick check.

---

## 3. server.py, line by line

### Lines 1-6: module docstring
How to run it (`python server.py`) and the reminder that stdout is reserved for MCP.

### Lines 8-23: imports
| Import | Used for |
|---|---|
| `from __future__ import annotations` | Lazy type hints (optional) |
| `json` | Converting data to JSON text (`_json`) |
| `logging`, `sys` | Logging to stderr |
| `Annotated`, `Any` | Type hints with descriptions |
| `unquote` | Decode `%20` into a space in resource URIs |
| `Field` (pydantic) | Describes and limits arguments (`ge=0`, `min_length=1`) |
| `FastMCP` | The server class |
| `ResourceError`, `ToolError` | Errors whose messages Claude sees |
| `ToolAnnotations` | Hints: read-only? destructive? |
| `database as db` | Our data layer, used as `db.something()` |

### Lines 25-26: logging
```python
logging.basicConfig(stream=sys.stderr, level=logging.INFO, format=...)
log = logging.getLogger("employee-mcp")
```
Sends log lines to **stderr** with time and level. `log` is used like `log.info("...")`.

### Lines 28-37: creating the server
```python
mcp = FastMCP(name="employee-management", instructions="...")
```
- `name`: how the server identifies itself.
- `instructions`: text Claude receives on connection. It explains what the server is for and hints at good usage (such as calling `list_departments` first).
- `mcp` is the object whose decorators (`@mcp.tool`, `@mcp.resource`, `@mcp.prompt`) register everything.

### Lines 40-42: tool annotations (hints for the client)
| Constant | read_only | destructive | idempotent | Meaning |
|---|---|---|---|---|
| `READ_ONLY` | yes | no | yes | Only reads; safe to repeat |
| `WRITE` | no | no | no | Adds data; repeating creates duplicates |
| `UPDATE` | no | yes | yes | Overwrites values; repeating gives the same result |

`openWorldHint=False` means the tool only touches our local database, not the internet. Clients (such as Claude Desktop) can use these hints to ask for confirmation before risky tools.

### Line 44: `EmployeeId`
```python
EmployeeId = Annotated[int, Field(description="The employee's numeric ID.", ge=1)]
```
A reusable type: an integer that must be at least 1, with a description. It is defined once and used in several tools.

### Lines 47-55: `_run()`, the error translator
```python
def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except db.ValidationError as exc:
        raise ToolError(str(exc)) from None
    except Exception as exc:
        log.exception("Database error")
        raise ToolError(f"Database error: {exc}") from None
```
Every tool calls the database through this wrapper.
- **Expected** problem (bad input): turn it into `ToolError` with the readable message. Claude sees it and can fix its request.
- **Unexpected** problem (a bug): log the full traceback to stderr and return a short message.

### How a tool works (applies to all of Lines 58-131)
```python
@mcp.tool(title="...", annotations=READ_ONLY)
def my_tool(arg: Annotated[str, Field(description="...")]) -> dict[str, Any]:
    """This docstring becomes the tool's description for Claude."""
```
- The **function name** is the tool name.
- The **docstring** is the description. Claude reads it to decide when to use the tool, so write it clearly.
- The **type hints and `Field`** become the input schema. The SDK validates arguments before your code runs (for example a negative `salary` is rejected automatically).
- The **return value** (a dict) is sent back as the result.
- Raising `ToolError` returns an error result to Claude.

### Tools

| Lines | Tool | What it does | Typical use |
|---|---|---|---|
| 58-62 | `get_all_employees` | Returns `{"count", "employees"}` | "Show everyone" |
| 65-71 | `get_employees_by_department(department)` | `db.get_employees_by_department` returns `(name, list)`, which is unpacked and returned with the official name | "Who works in engineering?" |
| 74-80 | `get_employee_by_id(employee_id)` | Returns one record. `None` becomes `ToolError("No employee found...")` | "Details of employee 5" |
| 83-95 | `filter_employees_by_salary(min_salary, max_salary)` | Optional bounds (default `None`). Rejects "neither given" and "min greater than max" before touching the DB | "Who earns over 90000?" |
| 98-109 | `create_employee(name, email, department, salary, hire_date=None)` | Inserts a row, logs it, returns a message plus the new record | "Add Jane to Finance at 70000" |
| 112-124 | `update_employee(employee_id, name, department, salary)` | Updates only the given fields. Builds `changes` by comparing before and after, so the reply shows what actually changed | "Give employee 3 a raise" |
| 127-131 | `list_departments()` | Departments with location and headcount | "Which departments exist?" |

Notes on details:
- `Annotated[float | None, Field(...)] = None` means the argument is optional. `ge=0` means at least 0.
- In `update_employee`, the dict comprehension `{k: {"from": before[k], "to": after[k]} for k in (...) if before[k] != after[k]}` keeps only the fields that really changed.
- `log.info("Created employee %s", id)` records an audit line in stderr.

### Lines 134-192: Resources

A **resource** is read-only data at a URI. Unlike tools, the *user* attaches it to the chat; Claude does not "call" it.

```python
@mcp.resource("employees://all", name=..., title=..., description=..., mime_type="application/json")
def all_employees_resource() -> str:
```
The function returns a JSON **string**. `mime_type` tells the client it is JSON.

Helpers:
- `_json(data)` (138-139): `json.dumps(..., indent=2, ensure_ascii=False)` gives readable JSON that keeps non-English characters.
- `_resource_call` (142-150): the same idea as `_run`, but raises `ResourceError` (the correct error type for resources).

| Lines | URI | Kind | Returns |
|---|---|---|---|
| 153-157 | `employees://all` | static | every employee |
| 160-164 | `employees://departments` | static | departments and headcount |
| 167-171 | `employees://salary-stats` | static | salary stats per department |
| 174-182 | `employees://employee/{employee_id}` | **template** | one employee |
| 185-192 | `employees://department/{department}` | **template** | one department's employees |

**Templates**: the `{employee_id}` in the URI must match the function's parameter name. For `employees://employee/3`, `employee_id` is the **string** `"3"`.
- `employee_resource` checks `isdigit()` and `>= 1` before converting to `int`, because URI values always arrive as text.
- `department_resource` uses `unquote()` so `Human%20Resources` becomes `Human Resources`.

### Lines 195-281: Prompts

A **prompt** is a reusable template the user chooses (for example from a `/` menu). It returns text that is sent to Claude as the user's message. Here each prompt **embeds fresh data** and **tells Claude which tools to use**. Prompts never modify data.

Helpers:
- `_prompt_error(message)` (201-204): returns a `ValueError`. In mcp 1.x, any error raised in a prompt is shown as `Error rendering prompt <name>: <message>`, so the real reason reaches the user.
- `_prompt_call(fn, *args)` (207-211): runs a database function and converts `ValidationError` into that prompt error.

| Lines | Prompt | Arguments | What it does |
|---|---|---|---|
| 214-225 | `salary_report` | none | Embeds salary stats and asks for a company-wide report |
| 228-239 | `department_summary` | `department` | Embeds that department's employees and asks for a summary table |
| 242-259 | `onboard_employee` | `name`, `email`, `department`, `salary` | Gives a **checklist**: validate, show details, wait for confirmation, then call `create_employee` |
| 262-281 | `compare_departments` | `department_a`, `department_b` | Embeds both departments' data and asks for a comparison. Rejects identical departments |

Details:
- `@mcp.prompt(name=..., title=...)` registers it; the function's docstring is the description in the menu.
- Prompt arguments arrive as strings, which is why `salary` is declared `str` in `onboard_employee`.
- Triple-backtick `json` blocks inside the f-string make Claude read the data as code.
- `onboard_employee` is a good example of a **safe workflow**: Claude is told to ask for confirmation before the write happens.

### Lines 284-291: starting the server
```python
def main() -> None:
    db.init_db()                       # make sure tables and sample data exist
    log.info("... starting (db: %s)", db.DB_PATH)
    mcp.run(transport="stdio")         # start listening on stdin/stdout (blocks forever)

if __name__ == "__main__":
    main()
```
`mcp.run(transport="stdio")` is the call that makes the program an actual MCP server.

---

## 4. tests/test_server.py (what it does)
- Starts `server.py` as a subprocess using `stdio_client` and talks to it with `ClientSession`, exactly as Claude would.
- Uses a temporary database (via `EMPLOYEE_DB_PATH`) so your real data is untouched.
- Helpers: `call()` (tool call), `read()` (resource), `get_prompt()` (prompt). They return `(is_error, data)`.
- Checks happy paths and error paths (duplicate email, unknown department, bad date, negative salary, missing prompt argument, etc.) and prints `PASS`/`FAIL`.
- Note: in mcp 1.x, result fields are camelCase (`isError`, `structuredContent`, `uriTemplate`).

Run it: `.venv\Scripts\python.exe tests\test_server.py`

---

## 5. Running and connecting

**Run and test**
```powershell
.venv\Scripts\python.exe database.py          # create DB, print departments
.venv\Scripts\python.exe tests\test_server.py # full automated check
.venv\Scripts\mcp.exe dev server.py           # MCP Inspector (browser UI), needs mcp[cli]
```

**Connect to Claude Desktop** (`claude_desktop_config.json`):
```json
{
  "mcpServers": {
    "employee-management": {
      "command": "D:\\MCP Project\\EmployeeManagementMCP\\.venv\\Scripts\\python.exe",
      "args": ["D:\\MCP Project\\EmployeeManagementMCP\\server.py"]
    }
  }
}
```

**Connect to Claude Code**
```powershell
claude mcp add employee-management -- "D:\MCP Project\EmployeeManagementMCP\.venv\Scripts\python.exe" "D:\MCP Project\EmployeeManagementMCP\server.py"
```

---

## 6. Example conversations (use cases)

| You say | What happens |
|---|---|
| "Show all employees in Finance" | Claude calls `get_employees_by_department("Finance")` |
| "Who earns between 60k and 80k?" | `filter_employees_by_salary(60000, 80000)` |
| "Add Jane Doe, jane@example.com, Sales, 58000" | `create_employee(...)` returns the new ID |
| "Raise employee 4 to 110000" | `update_employee(4, salary=110000)` shows from/to |
| Pick the `salary_report` prompt | Claude receives the stats and writes a report |
| Attach `employees://employee/2` | Claude reads that record as context |
| Pick `onboard_employee` | Claude validates, asks you to confirm, then creates |

---

## 7. How to extend it
**Add a new tool** (for example, delete an employee):
1. In `database.py`, write `delete_employee(employee_id)` with SQL and validation (raise `ValidationError` for problems).
2. In `server.py`, add:
   ```python
   @mcp.tool(title="Delete Employee", annotations=ToolAnnotations(destructiveHint=True))
   def delete_employee(employee_id: EmployeeId) -> dict[str, Any]:
       """Permanently delete an employee by ID."""
       _run(db.delete_employee, employee_id)
       return {"message": f"Employee {employee_id} deleted."}
   ```
3. Add a test in `tests/test_server.py`, then restart the client so it re-reads the tool list.

---

## 8. mcp 1.x vs 2.x (why the code looks this way)
| Topic | mcp 1.x (this project) | mcp 2.x |
|---|---|---|
| Server class | `FastMCP` from `mcp.server.fastmcp` | `MCPServer` from `mcp.server.mcpserver` |
| Errors | `mcp.server.fastmcp.exceptions` | `mcp.server.mcpserver.exceptions` |
| `title` / `version` on the server | not accepted | accepted |
| Prompt errors | wrapped as `Error rendering prompt ...: message` | `MCPError` passes through |
| Client result fields | camelCase (`isError`) | snake_case (`is_error`) |
