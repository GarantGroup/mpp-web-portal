"""
Tests for schedule-derived data aligned with Microsoft Project (MSPDI) functionality:
- MS Project currency scaling (hundredths of the currency unit) in the XML parser.
- Extraction of resources with rate tables A-E, calendars, custom fields, tasks and budget work.
- Master data import (dry run + commit + idempotency) and task persistence / replacement.
- Budget Work resource export on Task 0.
"""

import xml.etree.ElementTree as ET

from backend.app.db.models import (
    CalendarDB,
    CustomFieldDB,
    PortalUserDB,
    ProjectDB,
    RatePeriodDB,
    ResourceDB,
)
from backend.app.models.enums import RateTableEnum
from backend.app.services.mpxj_parser import parse_project_xml

NS = "http://schemas.microsoft.com/project"


def _add(parent, tag, text=None):
    el = ET.SubElement(parent, f"{{{NS}}}{tag}")
    if text is not None:
        el.text = str(text)
    return el


def _build_msproject_xml(task_name="MD Welding Job QX19", level2_name="Hull plates", build_number="16.0.1"):
    root = ET.Element(f"{{{NS}}}Project")
    _add(root, "Title", task_name)
    if build_number:
        _add(root, "BuildNumber", build_number)
    _add(root, "CurrencyCode", "EUR")
    _add(root, "CalendarUID", "14")
    _add(root, "MinutesPerDay", "600")
    _add(root, "MinutesPerWeek", "4200")
    _add(root, "DaysPerMonth", "30")

    attrs = _add(root, "ExtendedAttributes")
    ea = _add(attrs, "ExtendedAttribute")
    _add(ea, "FieldID", "205553664")  # 0x0C408000 -> Resource enterprise field
    _add(ea, "FieldName", "Text20")
    _add(ea, "Alias", "Team Name MD")

    cals = _add(root, "Calendars")
    base = _add(cals, "Calendar")
    _add(base, "UID", "14")
    _add(base, "Name", "Calendar 10/7 MD")
    _add(base, "IsBaseCalendar", "1")
    _add(base, "BaseCalendarUID", "-1")
    wds = _add(base, "WeekDays")
    for day in range(1, 8):
        wd = _add(wds, "WeekDay")
        _add(wd, "DayType", day)
        _add(wd, "DayWorking", "1")
        wts = _add(wd, "WorkingTimes")
        for f, t in (("08:00:00", "12:00:00"), ("13:00:00", "19:00:00")):
            wt = _add(wts, "WorkingTime")
            _add(wt, "FromTime", f)
            _add(wt, "ToTime", t)
    excs = _add(base, "Exceptions")
    ex = _add(excs, "Exception")
    period = _add(ex, "TimePeriod")
    _add(period, "FromDate", "2026-12-25T00:00:00")
    _add(period, "ToDate", "2026-12-25T23:59:00")
    _add(ex, "Name", "Christmas MD")
    _add(ex, "DayWorking", "0")
    derived = _add(cals, "Calendar")
    _add(derived, "UID", "41")
    _add(derived, "Name", "MD Welder Alpha")
    _add(derived, "IsBaseCalendar", "0")
    _add(derived, "BaseCalendarUID", "14")

    resources = _add(root, "Resources")
    r_null = _add(resources, "Resource")
    _add(r_null, "UID", "0")
    _add(r_null, "Name", "Null")
    r = _add(resources, "Resource")
    _add(r, "UID", "37")
    _add(r, "Name", "MD Welder Alpha")
    _add(r, "Type", "1")
    _add(r, "EmailAddress", "md.welder.alpha@test.lt")
    _add(r, "Group", "Specializuotas servisas")
    _add(r, "CalendarUID", "41")
    rates = _add(r, "Rates")
    for table, f, t, std, ot in (
        (0, "1984-01-01T00:00:00", "2024-02-01T08:00:00", "17", "25.5"),
        (0, "2024-02-01T08:00:00", "2149-12-31T23:59:00", "38", "57"),
        (3, "1984-01-01T00:00:00", "2149-12-31T23:59:00", "0", "0"),
    ):
        rate = _add(rates, "Rate")
        _add(rate, "RatesFrom", f)
        _add(rate, "RatesTo", t)
        _add(rate, "RateTable", table)
        _add(rate, "StandardRate", std)
        _add(rate, "OvertimeRate", ot)
        _add(rate, "CostPerUse", "0")
    budget_res = _add(resources, "Resource")
    _add(budget_res, "UID", "8")
    _add(budget_res, "Name", "Budget hours")
    _add(budget_res, "Type", "1")
    _add(budget_res, "IsBudget", "1")

    tasks = _add(root, "Tasks")

    def task(uid, name, level, summary=0, **extra):
        t = _add(tasks, "Task")
        _add(t, "UID", uid)
        _add(t, "ID", uid)
        _add(t, "Name", name)
        _add(t, "OutlineLevel", level)
        _add(t, "WBS", str(uid))
        _add(t, "Summary", summary)
        for k, v in extra.items():
            _add(t, k, v)
        return t

    t0 = task(0, task_name, 0, 1, PercentComplete=40, PercentWorkComplete=45, Cost="10000000", ActualCost="2500000")
    _add(t0, "Start", "2026-06-01T08:00:00")
    _add(t0, "Finish", "2026-08-31T19:00:00")
    task(1, "Phase 1", 1, 1, Duration="PT20H0M0S", Cost="500000")
    t2 = task(2, level2_name, 2, 0, Duration="PT10H0M0S", Work="PT10H0M0S", Cost="500000", ConstraintType=4)
    _add(t2, "ConstraintDate", "2026-06-02T08:00:00")
    link = _add(t2, "PredecessorLink")
    _add(link, "PredecessorUID", "1")
    _add(link, "Type", "1")
    _add(link, "LinkLag", "4800")  # tenths of a minute -> 480 minutes
    task(3, "Done milestone", 2, 0, Milestone=1, Manual=1)

    assigns = _add(root, "Assignments")
    a = _add(assigns, "Assignment")
    _add(a, "TaskUID", "0")
    _add(a, "ResourceUID", "8")
    _add(a, "BudgetWork", "PT100H30M0S")
    return ET.tostring(root, encoding="utf-8")


def test_msproject_costs_are_scaled_from_hundredths_but_plain_files_are_not():
    scaled = parse_project_xml(_build_msproject_xml())
    assert scaled["cost"] == 100000.0
    assert scaled["actual_cost"] == 25000.0

    plain = parse_project_xml(_build_msproject_xml(build_number=None))
    assert plain["cost"] == 10000000.0


def test_extracts_resources_rates_calendars_custom_fields_tasks_and_budget_work():
    parsed = parse_project_xml(_build_msproject_xml())

    assert parsed["budget_work_hours"] == 100.5
    assert parsed["minutes_per_day"] == 600
    assert parsed["currency_code"] == "EUR"

    worker = next(r for r in parsed["resources_detail"] if r["uid"] == 37)
    assert worker["email"] == "md.welder.alpha@test.lt"
    assert worker["group"] == "Specializuotas servisas"
    assert [(x["rate_table"], x["standard_rate"]) for x in worker["rates"]] == [("A", 17.0), ("A", 38.0), ("D", 0.0)]
    assert any(r["is_budget"] for r in parsed["resources_detail"] if r["uid"] == 8)

    base = next(c for c in parsed["calendars"] if c["uid"] == 14)
    assert base["is_base"] and len(base["weekdays"]) == 7 and len(base["exceptions"]) == 1
    assert next(c for c in parsed["calendars"] if c["uid"] == 41)["base_uid"] == 14

    assert parsed["custom_fields"][0]["entity"] == "Resource"
    assert parsed["custom_fields"][0]["alias"] == "Team Name MD"

    tasks = {t["uid"]: t for t in parsed["tasks"]}
    assert set(tasks) == {1, 2, 3}
    assert tasks[2]["predecessors"] == [{"predecessor_uid": 1, "link_type": 1, "lag_minutes": 480.0}]
    assert tasks[2]["constraint_type"] == 4 and tasks[2]["constraint_date"] is not None
    assert tasks[3]["is_milestone"] and tasks[3]["is_manual"]
    assert tasks[1]["is_summary"] and tasks[2]["outline_level"] == 2


def test_import_master_data_dry_run_commit_and_idempotency(client, db_session):
    files = {"file": ("md_schedule.xml", _build_msproject_xml(), "application/xml")}

    dry = client.post("/api/schedule/import-master-data?dry_run=true", files=files)
    assert dry.status_code == 200, dry.text
    dry_data = dry.json()
    assert dry_data["committed"] is False
    assert dry_data["resources_created"] == 1
    assert dry_data["rates_created"] == 2  # all-zero table D row is skipped
    assert dry_data["calendars_created"] == 1
    assert dry_data["custom_fields_created"] == 1
    assert db_session.query(ResourceDB).filter(ResourceDB.email == "md.welder.alpha@test.lt").first() is None

    committed = client.post("/api/schedule/import-master-data?dry_run=false", files=files)
    assert committed.status_code == 200, committed.text
    assert committed.json()["committed"] is True

    db_session.expire_all()
    res = db_session.query(ResourceDB).filter(ResourceDB.email == "md.welder.alpha@test.lt").first()
    assert res is not None
    assert res.department == "Specializuotas servisas"
    cal = db_session.query(CalendarDB).filter(CalendarDB.name == "Calendar 10/7 MD").first()
    assert cal is not None and cal.hours_per_day == 10.0 and cal.days_per_month == 30
    assert res.base_calendar_id == cal.id

    rates = db_session.query(RatePeriodDB).filter(RatePeriodDB.resource_id == res.id).order_by(RatePeriodDB.effective_date).all()
    assert [(r.rate_table, r.standard_rate) for r in rates] == [(RateTableEnum.A, 17.0), (RateTableEnum.A, 38.0)]
    assert rates[0].effective_date is None and rates[1].effective_date.isoformat() == "2024-02-01"
    assert rates[1].rates_to is None
    assert db_session.query(CustomFieldDB).filter(CustomFieldDB.field_id == "205553664").count() == 1

    again = client.post("/api/schedule/import-master-data?dry_run=false", files=files).json()
    assert again["resources_created"] == 0 and again["resources_matched"] == 1
    assert again["rates_created"] == 0 and again["calendars_created"] == 0 and again["custom_fields_created"] == 0


def test_import_persists_tasks_budget_work_and_replaces_them_on_upload(client, db_session):
    pm = db_session.query(PortalUserDB).filter(PortalUserDB.is_active == True).first()
    assert pm is not None

    name = "MD Task Persistence Job 8KP2"
    resp = client.post(
        "/api/projects/import-mpp",
        data={"owner": pm.display_name, "calendar_id": "1"},
        files={"file": ("md_tasks.xml", _build_msproject_xml(task_name=name), "application/xml")},
    )
    assert resp.status_code == 200, resp.text
    created = resp.json()
    assert created["tasks_imported"] == 3
    assert created["budget_work_hours"] == 100.5
    assert created["metrics"]["cost"] == 100000.0
    proj_id = created["id"]

    tasks = client.get(f"/api/projects/{proj_id}/tasks").json()
    assert tasks["task_count"] == 3
    by_uid = {t["uid"]: t for t in tasks["tasks"]}
    assert by_uid[2]["predecessors"] == [{"uid": 1, "type": 1, "lag_minutes": 480.0}]
    assert by_uid[2]["constraint_type"] == 4
    assert by_uid[3]["is_milestone"] is True and by_uid[3]["is_manual"] is True

    up = client.post(
        f"/api/projects/{proj_id}/upload-schedule",
        files={"file": ("md_tasks.xml", _build_msproject_xml(task_name=name, level2_name="Hull plates v2"), "application/xml")},
    )
    assert up.status_code == 200, up.text
    assert up.json()["tasks_imported"] == 3

    tasks = client.get(f"/api/projects/{proj_id}/tasks").json()
    assert tasks["task_count"] == 3
    assert "Hull plates v2" in [t["name"] for t in tasks["tasks"]]

    # Budget work is exported as a Work-type budget resource assigned to Task 0
    xml_resp = client.get(f"/api/projects/{proj_id}/template/xml")
    assert xml_resp.status_code == 200
    root = ET.fromstring(xml_resp.content)
    ns = {"p": NS}
    budget_work = [a for a in root.findall(".//p:Assignment", ns) if a.findtext("p:BudgetWork", namespaces=ns)]
    assert len(budget_work) == 1
    assert budget_work[0].findtext("p:TaskUID", namespaces=ns) == "0"
    assert budget_work[0].findtext("p:BudgetWork", namespaces=ns) == "PT100H30M0S"
    names = [r.findtext("p:Name", namespaces=ns) for r in root.findall(".//p:Resource", ns)]
    assert "Project Budget Work" in names
    # Project summary Task 0 stays present in every export
    assert root.find(".//p:Task/p:UID", ns).text == "0"

    proj = db_session.query(ProjectDB).filter(ProjectDB.id == proj_id).first()
    assert proj.budget_work_hours == 100.5
