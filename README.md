# Employee Management MCP Server

A Python MCP server (official `mcp` SDK 1.x) that manages employee and department records in a local SQLite database.

## Tools

| Tool | What it does | Parameters |
|---|---|---|
| `get_all_employees` | Lists every employee | — |
| `get_employees_by_department` | Employees in one department (case-insensitive) | `department` |
| `get_employee_by_id` | One employee's full record | `employee_id` |
| `filter_employees_by_salary` | Employees within a salary range, highest first | `min_salary`, `max_salary` (one or both) |
| `create_employee` | Adds a new employee | `name`, `email`, `department`, `salary`, `hire_date` (optional, YYYY-MM-DD) |
| `update_employee` | Changes name, department and/or salary | `employee_id`, plus any of `name`, `department`, `salary` |
| `list_departments` | Departments with location and headcount | — |

## Resources (read-only data you attach to a chat)

| URI | Content |
|---|---|
| `employees://all` | Every employee |
| `employees://departments` | Departments with location and headcount |
| `employees://salary-stats` | Headcount and min / avg / max / total salary per department |
| `employees://employee/{employee_id}` | One employee, e.g. `employees://employee/3` |
| `employees://department/{department}` | One department's employees, e.g. `employees://department/Engineering`. Use `%20` for spaces: `Human%20Resources` |

## Prompts (ready-made templates)

| Prompt | Arguments | What it does |
|---|---|---|
| `salary_report` | — | Company salary report by department |
| `department_summary` | `department` | Overview of one department's staff and pay |
| `onboard_employee` | `name`, `email`, `department`, `salary` | Checks the details, asks you to confirm, then creates the employee |
| `compare_departments` | `department_a`, `department_b` | Side-by-side comparison of two departments |

Prompts read current data but never change it. `onboard_employee` only creates the employee after you confirm.

## Database

`employees.db` (SQLite) sits next to `server.py` and is created with sample data on first start:

- **departments**: `id`, `name` (unique), `location`. Seeded with Engineering, Human Resources, Finance, Marketing and Sales.
- **employees**: `id`, `name`, `email` (unique), `department_id` → departments, `salary`, `hire_date`. Seeded with 12 employees.

To reset the data, delete `employees.db`. It is recreated the next time the server starts, or when you run `python database.py`.
To use a different database file, set the `EMPLOYEE_DB_PATH` environment variable.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe database.py
```

## Connect to Claude Desktop

1. Open Claude Desktop → **Settings → Developer → Edit Config**. This opens `%APPDATA%\Claude\claude_desktop_config.json`.
2. Add the server. Use double backslashes in JSON paths:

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

3. Quit Claude Desktop completely (including from the system tray) and start it again.
4. In a chat, click the **+** button below the message box:
   - **Connectors** → `employee-management` lists the 7 tools.
   - `employee-management` → pick a **resource** (for example *All Employees*) to attach it to the message, or pick a **prompt** (for example *Salary Report*). If the prompt has arguments, a form opens for them.
   Resources with a `{placeholder}` may not appear in the menu. To read one, ask Claude, e.g. "Show employee 3".

## Connect to Claude Code

```powershell
claude mcp add employee-management -- "D:\MCP Project\EmployeeManagementMCP\.venv\Scripts\python.exe" "D:\MCP Project\EmployeeManagementMCP\server.py"
```

Then type `/mcp` inside Claude Code to see the server and its tools.

- **Resources:** type `@` and choose from the list, or type the reference directly:
  `@employee-management:employees://salary-stats summarise this`
- **Prompts:** run them as slash commands, with arguments separated by spaces:
  - `/mcp__employee-management__salary_report`
  - `/mcp__employee-management__department_summary Engineering`
  - `/mcp__employee-management__compare_departments Engineering Sales`
  - `/mcp__employee-management__onboard_employee Jamal jamal@example.com Finance 70000`

After changing `server.py`, reconnect the server with `/mcp` → `employee-management` → **Reconnect**, or start a new session.

## Use from your own chatbot (client.py)

`client.py` is an MCP client that starts `server.py` itself. With the virtual environment active:

    python client.py          # interactive: tools, call, resources, read, prompts, prompt

In code, use `EmployeeClient`: give `tools_for_llm()` to your LLM and run its tool requests with `call_tool()`.
It is read-only by default; create and update need `EmployeeClient(allow_write=True)` (command line: `--write`).

## Example prompts

- "Show me all employees."
- "Who works in Engineering?"
- "Get details of employee 5."
- "List employees earning between 60,000 and 90,000."
- "Add Jamal Hossain, jamal@example.com, to Finance with a salary of 70000."
- "Move employee 3 to Marketing and raise their salary to 85000."

## Testing

```powershell
.\.venv\Scripts\python.exe tests\test_server.py
```

The test starts the server over stdio, the same way Claude does, against a temporary database. It checks the lists of tools, resources and prompts and uses every one of them, including the error cases (45 checks).

To browse the tools interactively, use the MCP Inspector:

```powershell
.\.venv\Scripts\mcp.exe dev server.py
```

## Troubleshooting

- **Server not showing up**: check the logs in `%APPDATA%\Claude\logs\mcp-server-employee-management.log`. Make sure both paths in the config exist.
- The server writes its logs to stderr only, because stdout carries the MCP protocol.
