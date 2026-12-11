# TASK BACKLOG

## In Progress
*(Leave empty or put currently assigned task here)*

## Planned (Backlog)
- [ ] [SEC-3] Tighten project ownership authorization (`_is_project_owner`), Graph OData/UUID input validation, and DOM-XSS / CSP hardening in `index.html`.
- [ ] [TEST] Expand automated pytest coverage for MSPDI XML schema validation.
- [ ] [FEAT] Implement audit logging for resource rate modifications.
- [ ] [UI] Improve user experience for calendar exception imports.




## Completed
- [x] Initial project scaffolding and directory structure setup.
- [x] Hyper-V deployment script and Ubuntu 24.04 provisioning configuration.
- [x] Entra ID SSO integration and emergency admin authentication gate.
- [x] Dual compose setup (`docker-compose.yml` for Postgres, `docker-compose.sqlite.yml` for dev).
- [x] Core resource rate tables (A–E) and base calendar XML export pipeline.
- [x] Fix MS Project XML calendar export: omit BaseCalendarUID on base calendars, enforce 51-char limit, sort project calendar first, and output UTF-8 XML declaration so calendars appear in MS Project Desktop calendar menu.
- [x] Refactor project list: move export (.XML), upload, refresh, and close/reopen buttons to a dedicated terminal Actions column.
- [x] Project owner selection from portal users in project template creation & Admin project ownership transfer endpoint and modal UI.
- [x] Align Baseline Cost, Budget Cost, and Baseline Budget Cost parsing and snapshot calculation with Microsoft Project logic during schedule upload action.
- [x] Microsoft SQL Server migration engine, dialect abstraction (pyodbc/pymssql), container compose (`docker-compose.mssql.yml`), and automated data transfer utility (`backend/app/scripts/migrate_to_mssql.py`).
- [x] Fix character encoding mojibake for Baltic and international text: enforce native NVARCHAR Unicode columns on Microsoft SQL Server and add defensive Baltic mojibake restoration utility.
- [x] Add option to remove calendar from calendar list for Administrator role users (`DELETE /api/calendars/{calendar_id}`) with cascade cleanup, assignment guards, and audit trail.
- [x] Add function to import new project from MPP file (`POST /api/projects/import-mpp`), requiring Project Manager assignment from registered portal users and naming project from top task description.
- [x] Fix MPP binary file import: repair inverted JVM initialization logic in MPXJ parser and implement multi-stage JVM runtime auto-discovery (settings, JAVA_HOME, common Windows JDK/JBR paths, JPype default) with Windows signal suppression.
- [x] Comprehensive cybersecurity architecture & codebase audit with prioritized hardening recommendations.
- [x] [SEC-1] Harden Entra SSO code exchange (`id_token` audience/tenant verification, OAuth2 CSRF `state` & PKCE `code_verifier` support) and spoof-resistant IP/account rate limiting.
- [x] [SEC-2] Run Docker container as non-root `mppuser` (`Dockerfile`), enforce `no-new-privileges:true` in Compose, and disable runtime `.env` overwrite in production (`POST /api/entra/config`).
- [x] Fix schedule upload verification (`POST /api/projects/{project_id}/upload-schedule`) to allow updating existing MPP-imported projects with auto-generated `PRJ-...` ERP numbers when the schedule matches the project name (`title`, `task_name`, or filename stem).
- [x] Add option to modify project display name (`PUT /api/projects/{project_id}/name` and inline edit modal in Portfolio UI) while initializing from Task 0 on first import and keeping task names unaffected.
- [x] Fix MS Project XML template export so all resources appear in MS Project Desktop Resource Sheet: assign contiguous 1-based `<ID>` row numbers (while keeping stable `<UID>`), place the Budget resource after active resources instead of injecting `ID=9999` first, and emit top-level `<MaxUnits>`, `<StandardRate>`, `<OvertimeRate>`, and `<AccrueAt>` tags.
- [x] Fix browser XML template download failures (`Couldn't download - Network issue` / `Couldn't download - Try again later` with raw blob UUID) by delaying `URL.revokeObjectURL` cleanup (60s), awaiting template download before tab navigation/alerts, and adding explicit `Content-Length` and `Cache-Control` headers on XML export responses.
- [x] Fix schedule upload verification (`POST /api/projects/{project_id}/upload-schedule`) to use technical schedule fields (`PortalProjectGUID` in Task 0 `Text30`, Task 0 `<GUID>`, and MPXJ Project GUID) and project name/ERP matching so uploading an `.mpp` file with a stale `Task 0 Text1` ERP (e.g. `'26-0980'` on target row `'25-0980'`) updates existing project information without false mismatch rejection.
- [x] Inspect uploaded `26-0980_vessel_of_nothing.mpp` schedule, add leaf-task `% Complete` / `% Work Complete` / `Cost` / `Actual Cost` rollup fallback in `mpxj_parser.py`, emit zero-work `<Work>PT0H0M0S</Work>` and `<Units>0</Units>` on the `Project Budget` (`UID=9999`) Cost resource assignment in `xml_generator.py`, and disable HTTP response caching on `/api/portfolio` so updated progress metrics appear immediately.
- [x] [REFACTOR] Merge per-project Upload button into unified Import from MPP workflow (`POST /api/projects/import-mpp`): automatically detect and update existing projects when matched by technical GUID, ERP code, or project name, and fall back to creating a new project when not found.
- [x] [REFACTOR] Align portal with MS Project file functionality (inspected `25-0853_ONEGO_RIO_welding_jobs_mano.mpp`): fix MS Project currency scaling in the XML parser, parse Task 0 `BudgetWork` and export it as a Work budget resource, import resources/rate tables A–E/calendars/custom fields from a schedule (`POST /api/schedule/import-master-data`), persist tasks with predecessors/constraints (`project_tasks`, `GET /api/projects/{id}/tasks`, Alembic `3d6648decc00`), and fix test isolation in `test_import_mpp_rejects_missing_or_invalid_pm`.
- [x] [SEC/TEST] Add test database isolation guard in `tests/conftest.py` to force throwaway SQLite engine before app import, assert `sqlite` dialect on startup, and prevent `pytest` from ever touching production MSSQL/PostgreSQL databases.
- [x] [FIX] Verify production Microsoft SQL Server (`Garant_MPP_hub`) schema alignment (`project_tasks`, `project_task_links`, `projects.budget_work_hours`), escape URL-encoded `%` in `alembic/env.py` to fix `configparser` interpolation errors, and stamp Alembic revision `3d6648decc00 (head)`.
- [x] [REFACTOR] Full MPP schedule upload/update and complete MS Project Desktop export: sync custom calendars, custom resources with Rate Tables A–E, custom fields, full task attributes (dates, actuals, baselines, work, fixed cost, constraints, deadline, task calendar, notes, extended attributes, predecessors), and task-to-resource assignments (`project_assignments`, Alembic `a4142aed2d97`) on project import/upload, and serialize all stored project schedule data in MSPDI XML export.
- [x] [REFACTOR] Wire Project Manager owner group collapse/expand toggle (`toggleOwnerGroup` / `collapsedPortfolioOwners`) in Portfolio view (`backend/app/static/index.html`) with chevron state indicator and search filter coordination.
- [x] [REFACTOR] Rebrand portal UI to GARANT Service corporate identity (`#001C36` primary deep navy, `#C02F2E` accent red, official transparent logo `backend/app/static/garant-service-logo.png`, login gate and header styling).
- [x] Add Admin-only project deletion (`DELETE /api/projects/{project_id}` with audit log, cascading removal of dependent schedule data) and a Delete action button in the Portfolio list Actions column.
- [x] [REFACTOR] Department filter for AD enterprise resources in the New Project template: persist selected departments per project (`projects.resource_departments`), export only active AD resources from those departments plus all locally created resources, project team members and task-assigned resources (so resources added in MS Project Desktop survive import/refresh), `GET /api/resources/departments`, and a department picker in the New Project form.
- [x] [REFACTOR] Admin-only resource type (Work / Material / Cost) management: `PUT/PATCH /api/resources/{resource_id}/type` with audit log and a Type column in the Resources tab (dropdown for Admin, read-only badge for other roles).
