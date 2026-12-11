```markdown
# SYSTEM STATE & ARCHITECTURE DIRECTORY

**Project Name:** MS Project Centralized Resource & Template Hub (`mpp-web-portal`)  
**Target Environments:** Ubuntu Server 24.04 LTS (Hyper-V VM) & Local Development

---

## 1. Technology Stack
- **Backend Framework:** FastAPI >= 0.110.0 (Python 3.11+, Uvicorn, Pydantic v2)
- **Database & ORM:** SQLAlchemy 2.0+, Alembic (Multi-engine: Microsoft SQL Server 2022 / PostgreSQL 16 / SQLite for local testing)
- **Database Drivers:** `pyodbc` (ODBC Driver 17/18 for SQL Server), `pymssql` (pure-Python FreeTDS), `psycopg2` / `psycopg3` (PostgreSQL), `sqlite3`
- **Project File Processing:** MPXJ >= 16.10.0 + JPype1 (read/parse `.mpp`/`.xml`), Native MSPDI XML serializer (export `.xml`)
- **Authentication & Directory Sync:** Microsoft Entra ID (MSAL, Microsoft Graph API, PyJWT) + Emergency Local Admin
- **Containerization:** Docker Engine, Docker Compose v2 (Multi-profile: `docker-compose.yml` for Postgres, `docker-compose.mssql.yml` for MS SQL Server, `docker-compose.sqlite.yml` for dev)
- **Web Server / Reverse Proxy:** NGINX with 50MB upload buffer for project files

---

## 2. Core Functional Modules
1. **Resource Directory & Entra ID Sync:**
   - Fetches users/identities from Entra ID (UPN, Name, Email, Department).
   - Manages unified resource identities across project schedules.
2. **Multi-Tier Cost Rate Tables:**
   - Stores and serializes 5 distinct rate tables per resource:
     - Table A (0): Standard internal rate.
     - Table B (1): Overtime / Special shifts.
     - Table C (2): Customer-billable / Consulting rate.
     - Table D (3): Subcontractor rate.
     - Table E (4): Emergency / Reserved rate.
3. **Calendar & Working Time Engine:**
   - Base 5-day / 40-hour work week calendars.
   - Holiday and vacation exceptions (`DayWorking=0` / `DayWorking=1`) using `holidays` library.
   - Admin calendar management: creation, weekly shift updates, renaming, hiding/unhiding, and permanent deletion (`DELETE /api/calendars/{calendar_id}`) with resource/project assignment guards and cascade cleanup.
4. **Template Export & Schema Generator:**
   - Generates compliant MS Project XML templates containing injected resources, cost tables, extended attributes (`Text1-Text30`, `Cost1-Cost10`, `Flag1-Flag20`), and base calendars.
   - Assigns contiguous 1-based `<ID>` row numbers across exported resources (while preserving stable database `<UID>` and `<GUID>` identities) with top-level `<MaxUnits>`, `<StandardRate>`, `<OvertimeRate>`, and `<AccrueAt>` fields so all resources render properly in MS Project Desktop's **Resource Sheet** view as well as the Task Resource Names dropdown.
   - Reliable Browser XML Download Delivery: returns UTF-8 byte responses with explicit `Content-Length`, `Cache-Control: no-store`, and `Access-Control-Expose-Headers: Content-Disposition`, paired with a delayed `URL.revokeObjectURL` (60s) and non-blocking `alert()` scheduling in `index.html` so Chromium (Chrome/Edge) downloads never fail with `Couldn't download - Network issue` or `Couldn't download - Try again later`.
5. **Authentication Gate, Security Hardening & Portfolio Governance:**
   - Mandatory login gate via Microsoft Entra ID SSO with OAuth2 CSRF `state`, PKCE (`code_verifier` / `S256`), and strict `id_token` audience (`aud`) and tenant (`tid`) verification.
   - Emergency fallback admin user (`emergency_admin`) protected by constant-time comparison and spoof-resistant IP + per-account brute-force rate limiting.
   - Runtime `.env` file modification via API (`POST /api/entra/config`) strictly blocked in `production` mode; Docker container runs as unprivileged `mppuser` with `no-new-privileges:true`.
   - Project template creation selects project owner exclusively from active portal users.
   - Admin-exclusive project ownership transfer (`PUT /api/projects/{id}/transfer`) with audit trail.
   - Admin-exclusive project deletion (`DELETE /api/projects/{id}`, Delete button in Portfolio Actions column with confirmation): removes stage statuses, snapshots, team members, tasks, task links and assignments via ORM cascades and writes a `PROJECT`/`DELETE` audit log entry.
   - Collapsible Portfolio Owner Groups (`index.html`): clicking any Project Manager group header/chevron toggles visibility of that manager's project rows (`collapsedPortfolioOwners`), persists state across portfolio refreshes, and coordinates cleanly with live portfolio search filtering.
   - GARANT Service Corporate Branding (`index.html`, `backend/app/static/garant-service-logo.png`): applies official GARANT Service palette (`#001C36` Primary Deep Navy / `#C02F2E` Brand Accent Red), favicon, and transparent logo across the login gate and application header.
6. **Schedule Upload & Baseline/Budget Cost Engine (MS Project Compliant):**
   - Adheres to Microsoft Project logic: Task 0 Budget Resource assignments define `Budget Cost` and `Baseline Budget Cost`.
   - Work baseline costs roll up from leaf tasks when summary baseline cost is omitted or zero.
   - Harmonizes project master budget (`ProjectDB.budget_cost`) and snapshot metrics upon schedule upload.
   - Unified MPP Project Import & Update (`POST /api/projects/import-mpp`): automatically checks whether an uploaded `.mpp` or `.xml` schedule matches an existing project (by technical GUID, ERP code, or project/task name) and updates its portfolio snapshot, metrics, budget, and team resources; if no matching project exists, creates a new project assigned to the selected PM using the top task description as project title. Per-project Upload buttons in the Portfolio table have been merged into this unified **Import from MPP** action.
   - Editable Project Display Name (`PUT /api/projects/{project_id}/name`): allows the project owner PM or Admin to modify the portal project name after initial import without altering any task names inside the MS Project schedule or breaking subsequent schedule uploads.
   - Schedule Upload Verification & Technical GUID Binding (`POST /api/projects/{project_id}/upload-schedule`): embeds and extracts technical schedule identifiers (`PortalProjectGUID` in Task 0 `Text30` `FieldID=188744016`, Task 0 `<GUID>`, and MPXJ `ProjectProperties.getGUID()`), binds the schedule's technical GUID to `ProjectDB.project_guid` and audit history upon import/upload, and updates project metrics, budget, start date, and team resources without failing when `Task 0 Text1` contains a stale ERP code from a reused template.
   - Leaf-Task Progress Rollup & Zero-Work Budget Assignment: rolls up `% Complete`, `% Work Complete`, `Cost`, `Actual Cost`, `Start`, and `Finish` from leaf tasks whenever Task 0 reports `0%` (e.g. Manual calculation mode in MS Project), sets `<Work>PT0H0M0S</Work>` and `<Units>0</Units>` on the `Project Budget` (`UID=9999`) Cost resource assignment in exported XML so MS Project Desktop never injects phantom work onto Task 0, and enforces `Cache-Control: no-store` on `/api/` endpoints so portfolio metrics refresh immediately after upload.
   - Robust JVM & MPXJ runtime bridge (`_find_jvm_path`): automatically discovers JVM libraries across `settings.JVM_PATH`, `JAVA_HOME`, Windows JDK/JBR installations (Android Studio JBR, Adoptium, Corretto, Microsoft OpenJDK), and JPype defaults, while isolating first-chance Windows probe signals.

7. **Microsoft SQL Server Engine & Migration Automation:**
   - Dialect-aware connection pooling and engine initialization (`configure_engine`) supporting `mssql+pyodbc` (with `fast_executemany`) and `mssql+pymssql`.
   - Zero-data-loss CLI migration script (`backend/app/scripts/migrate_to_mssql.py`) with topological foreign-key batching and `SET IDENTITY_INSERT` handling.
   - Containerized MS SQL Server 2022 deployment via `docker-compose.mssql.yml`.
   - Alembic URL-encoded password interpolation fix (`alembic/env.py` escapes `%` to `%%` for `configparser`), with production MSSQL database verified and stamped at head revision `3d6648decc00`.
8. **Unicode Character Integrity & Mojibake Prevention:**
   - Enforces `NVARCHAR` Unicode column compilation for MS SQL Server across all SQLAlchemy text definitions (`backend/app/db/session.py`).
   - Dynamic schema alignment (`_ensure_mssql_unicode`) to convert existing single-byte `VARCHAR` columns to `NVARCHAR` while preserving indexes and nullability.
   - Restores Baltic special characters (`ą, č, ę, ė, į, š, ų, ū, ž`) across calendar exceptions, resources, projects, and user display names.
9. **MS Project (MSPDI) Schedule Alignment — Master Data, Tasks & Budget Work:**
   - Currency scaling: `parse_project_xml` treats MSPDI files saved by Microsoft Project (identified by `<BuildNumber>`) as storing currency in hundredths of the unit and rescales `Cost`, `ActualCost`, `BaselineCost`, `BudgetCost`; portal/test generated XML (no `BuildNumber`) stays plain currency. `.mpp` files are converted through MPXJ's `MSPDIWriter` into the same extraction path (`_mpxj_to_mspdi_root`), so `.mpp` and `.xml` agree.
   - `backend/app/services/mspdi_master_data.py` (`extract_master_data`): resources (type, group, e-mail, calendar, rate tables A–E with dated periods, extended attributes), calendars (weekdays, shifts, exceptions), custom field definitions (entity from FieldID high byte), tasks (WBS, outline, type, milestone, manual mode, dates, actuals, baselines, work, fixed cost, constraints, deadline, task calendar, notes, extended attributes, predecessor links with lag), task-to-resource assignments (`assignments`), and Task 0 `BudgetWork` hours. Extra keys are added to the parser result; existing keys are unchanged.
   - `backend/app/services/schedule_sync.py`: `sync_project_schedule_data` runs automatically during both `POST /api/projects/import-mpp` (create or update) and `POST /api/projects/{project_id}/upload-schedule`, non-destructively upserting custom calendars (and binding the project's base calendar), custom fields, custom resources with Rate Tables A–E and resource field values, linking project team members, and replacing `project_tasks`, `project_task_links`, and `project_assignments` (`replace_project_tasks`, `replace_project_assignments`). `import_master_data` shares the same core upsert logic for `POST /api/schedule/import-master-data`.
   - Endpoints: `POST /api/schedule/import-master-data?dry_run=` (Admin) and `GET /api/projects/{project_id}/tasks`. `import-mpp` / `upload-schedule` responses include `budget_work_hours`, `tasks_imported`, `assignments_imported`, and `master_data_sync`.
   - Schema: `projects.budget_work_hours`, `project_tasks` (including full task fields, notes, baselines, calendar_uid, extended_attributes_json), `project_task_links`, and `project_assignments` (Alembic `3d6648decc00` -> `a4142aed2d97`; additive columns also covered by `_ensure_schema_columns`).
   - Full MS Project Desktop Export (`GET/POST /api/projects/{project_id}/template/xml`, `build_ms_project_xml`): exports Project Summary Task 0, all stored project tasks (`1..N`) with WBS/outline/dates/durations/work/progress/costs/baselines/constraints/deadline/notes/task calendar/predecessor links/extended attributes, all active and custom calendars (base + derived resource calendars), all active and assigned resources with Rate Tables A–E and contiguous 1-based `<ID>` row numbers, all portal/imported custom fields, Task 0 Cost (`UID=9999`) and Work (`UID=9998`) budget assignments, and all stored task-to-resource assignments.
   - AD Resource Department Filter (New Project template): `projects.resource_departments` (JSON list, NULL = no filter; Alembic `a8429f021abc` + `_ensure_schema_columns`), set via `POST /api/projects` `resource_departments` and the New Project department picker (`GET /api/resources/departments` lists distinct departments of active AD resources). With a filter, `build_ms_project_xml` exports only active AD resources (`ad_upn` set) whose department matches (case-insensitive) plus always all locally created resources (no `ad_upn`), project team members (incl. resources added in MS Project Desktop and linked to the team on import) and task-assigned resources; AD resources without a department are excluded. Without a filter the export is unchanged.
   - Resource Type (Work / Material / Cost) management: Admin-only `PUT/PATCH /api/resources/{resource_id}/type` (`ResourceTypeUpdateRequest`, audit action `UPDATE_TYPE`) with a Type column in the Resources tab (dropdown for Admin, badge for other roles); stored in existing `resources.resource_type`, no schema change. Export mapping unchanged (Cost = `Type=0` + `IsCostResource=1`).
   - Test DB Isolation Guard (`tests/conftest.py`): forces `MSSQL_HOST=""` and `DATABASE_URL="sqlite:///./test_app_engine.db"` prior to `backend.app` module imports, asserts `app_engine.dialect.name == "sqlite"` during session setup, and cleans up `test_app_engine.db` on teardown so `pytest` never connects to or modifies the production database.


---

## 3. High-Risk / Protected Core Components (DO NOT BREAK)
- `backend/app/` XML generation logic conforming to `http://schemas.microsoft.com/project`.
- Alembic database schema migrations (`alembic/versions/`).
- Hyper-V VM deployment automation (`deploy/Create-HyperV-LinuxVM.ps1` and `deploy/ubuntu-vm-install.sh`).
- Container service definitions in `docker-compose.yml`.