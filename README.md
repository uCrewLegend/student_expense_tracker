# Student Expense Tracker: Prototype

BCS 305 Software Architecture, Course Project. A working prototype of the
Student Expense Tracker described in the project report. It is a **modular
monolith with ports and adapters** (report Section 6): one Python web
application and one background worker, sharing one SQLite database.

- **Language:** Python 3.10 or later
- **Web framework:** Flask
- **Database:** SQLite (built into Python, no server needed)

## 1. Setup (Visual Studio Code)

1. Open the `student_expense_tracker` folder in VS Code (**File > Open Folder**).
2. Open a terminal (**Terminal > New Terminal**) and create a virtual environment:

   ```bash
   python -m venv .venv
   ```

3. Activate it:

   - Windows: `.venv\Scripts\activate`
   - macOS / Linux: `source .venv/bin/activate`

4. Install the dependency:

   ```bash
   pip install -r requirements.txt
   ```

5. If VS Code asks which interpreter to use, choose the one inside `.venv`.

## 2. Run the prototype

Create the demo database (this deletes and recreates `expense_tracker.db`):

```bash
python seed.py
```

Start the web application:

```bash
python app.py
```

Open <http://127.0.0.1:5000> in a browser and log in.

| Email            | Password  | Notes                                   |
|------------------|-----------|-----------------------------------------|
| demo@cud.ac.ae   | Demo12345 | Main demo account, with data and budgets |
| sara@cud.ac.ae   | Demo12345 | Member of the "Apartment 12" group      |
| omar@cud.ac.ae   | Demo12345 | Member of the "Apartment 12" group      |

Start the background worker in a **second terminal** (it sends queued email
notifications, retries failed ones and closes ended budget periods):

```bash
python worker.py          # runs every 60 seconds
python worker.py --once   # runs once and exits
```

## 3. Run the tests

```bash
python -m unittest -v
```

42 tests cover the use cases, the alternative flows, the design patterns and
the architecture rule that modules may only use each other's public files.

## 4. Simulating failures for the demo

| To show                                   | Set before starting the app or worker |
|-------------------------------------------|----------------------------------------|
| Exchange rate provider down (UC-03, 3a-1) | `RATE_PROVIDER_OFFLINE=1`              |
| Email delivery failure (UC-14, 9a)        | `EMAIL_SERVICE_OFFLINE=1`              |

Windows PowerShell: `$env:RATE_PROVIDER_OFFLINE="1"`, then `python app.py`.
macOS / Linux: `RATE_PROVIDER_OFFLINE=1 python app.py`.

With the rate provider down, a foreign-currency expense uses the last stored
rate and is marked as estimated. With email down, the shared expense is still
stored and the worker reports the notification as failed and retries it.

## 5. Use cases implemented

| Use case | Where to see it |
|----------|-----------------|
| UC-03 Log Expense, with validation, session-expiry form restore, foreign currency, idempotent retry and budget check in one transaction | Add Expense |
| UC-08 Set Budget, with overlap check, edit or cancel, default 80% threshold and warning when spending already exceeds the limit | Budgets > New budget |
| UC-10 Evaluate Budget Status: Within limit, Near limit, Exceeded, with one notification per newly crossed level and one combined notification when both are crossed | Runs after every expense; see Notifications |
| UC-12 View Spending Summary, with period and filters, category drill-down, weekly trend, budget status, empty-period message, estimated-rate notice and CSV export | Summary |
| UC-14 Split Shared Expense, with equal or custom split, running total, left-member check, balances, settlements and notification retry | Groups |
| Budget lifecycle state machine: Active, Deactivated, Closed, deletion keeping closed periods | Budgets, and `worker.py` |
| Registration, login, 30-minute session, lockout after 5 failed logins in 10 minutes | Log in / Register |

**Not implemented in the prototype:** financial counsellor sharing (FR-31),
the administrator module, receipt upload, recurring expenses, email
invitation links (members are added directly by email), account deletion and
data export, and editing an existing expense (expenses can be deleted).

## 6. Project structure and architecture mapping

Each folder is one module from the component diagram (report Section 5.3).
Modules call each other only through their `service.py` (or the
`rate_provider.py` port). `tests/test_web_and_architecture.py` fails if this
rule is broken.

```
student_expense_tracker/
├── app.py                     Web Application process (registers every module)
├── worker.py                  Background Worker process
├── database.py                Shared SQLite connection
├── schema.sql                 Database tables, one group per module
├── seed.py                    Demo data
├── identity/                  Identity and Access module
├── audit/                     Audit Log module
├── expense_ledger/            Expense Ledger module (UC-03, income, categories)
├── budget/                    Budget Management module (UC-08, UC-10, lifecycle)
├── reporting/                 Reporting module (UC-12, CSV export)
├── shared_expenses/           Shared Expenses module (UC-14)
├── notifications/             Notifications module (outbox and retry)
├── currency/                  Currency Conversion module (port, adapter, cache)
├── templates/  static/        Web User Interface
└── tests/                     Automated tests
```

| Component (Section 5.3) | Code |
|-------------------------|------|
| Web User Interface | `templates/`, `static/` |
| Web Application | `app.py` |
| Identity and Access | `identity/service.py` (`AccountService`) |
| Expense Ledger | `expense_ledger/service.py` (`ExpenseService`, `IncomeService`, `CategoryService`) |
| Budget Management | `budget/service.py` (`BudgetService`), `budget/evaluator.py`, `budget/periods.py` |
| Reporting | `reporting/service.py` (`SummaryService`, `ExportService`) |
| Shared Expenses | `shared_expenses/service.py` (`GroupService`), `shared_expenses/split_strategies.py` |
| Notifications | `notifications/service.py` (`NotificationService`, `EmailDeliveryGateway`) |
| Audit Log | `audit/service.py` (`AuditLog`) |
| Currency Conversion | `currency/rate_provider.py` (`IRateProvider`, `ExchangeRateAdapter`), `currency/rate_cache.py` |
| Background Worker | `worker.py` |
| Relational Database | `schema.sql`, `expense_tracker.db` |

## 7. Design patterns in the code

| Pattern | Classes | File |
|---------|---------|------|
| Facade | `ExpenseService`, `BudgetService`, `SummaryService`, `GroupService`, `NotificationService` | each module's `service.py` |
| Strategy | `PeriodStrategy`: `WeeklyPeriod`, `MonthlyPeriod`, `SemesterPeriod`, `CustomPeriod` | `budget/periods.py` |
| Strategy | `SplitStrategy`: `EqualSplit`, `CustomSplit` | `shared_expenses/split_strategies.py` |
| Adapter | `ExchangeRateAdapter` adapts `ThirdPartyRateApi` to `IRateProvider` | `currency/rate_provider.py` |

The external exchange rate provider and email service are simulated inside
the code (`ThirdPartyRateApi`, `EmailDeliveryGateway`) so the demo runs
without internet access.
