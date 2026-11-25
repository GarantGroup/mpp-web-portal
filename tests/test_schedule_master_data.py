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


def _build_full_roundtrip_xml(
    project_name="Full Roundtrip Vessel Overhaul 99Z",
    cal_name="Offshore 12/7 Custom Cal",
    res_name="Custom Offshore Welder Z9",
    res_email="offshore.welder.z9@test.lt",
    task2_name="Main Engine Shaft Alignment",
    extra_res_name=None,
):
    root = ET.Element(f"{{{NS}}}Project")
    _add(root, "Title", project_name)
    _add(root, "BuildNumber", "16.0.1")
    _add(root, "CurrencyCode", "EUR")
    _add(root, "CalendarUID", "25")
    _add(root, "MinutesPerDay", "720")
    _add(root, "MinutesPerWeek", "5040")
    _add(root, "DaysPerMonth", "30")

    attrs = _add(root, "ExtendedAttributes")
    ea_task = _add(attrs, "ExtendedAttribute")
    _add(ea_task, "FieldID", "188743734")  # Task Text2
    _add(ea_task, "FieldName", "Text2")
    _add(ea_task, "Alias", "Work Package Code")

    cals = _add(root, "Calendars")
    base = _add(cals, "Calendar")
    _add(base, "UID", "25")
    _add(base, "Name", cal_name)
    _add(base, "IsBaseCalendar", "1")
    wds = _add(base, "WeekDays")
    for day in range(1, 8):
        wd = _add(wds, "WeekDay")
        _add(wd, "DayType", day)
        _add(wd, "DayWorking", "1")
        wts = _add(wd, "WorkingTimes")
        wt = _add(wts, "WorkingTime")
        _add(wt, "FromTime", "07:00:00")
        _add(wt, "ToTime", "19:00:00")
    excs = _add(base, "Exceptions")
    ex = _add(excs, "Exception")
    tp = _add(ex, "TimePeriod")
    _add(tp, "FromDate", "2026-07-06T00:00:00")
    _add(tp, "ToDate", "2026-07-06T23:59:00")
    _add(ex, "Name", "Statehood Day Offshore")
    _add(ex, "DayWorking", "0")

    derived = _add(cals, "Calendar")
    _add(derived, "UID", "125")
    _add(derived, "Name", res_name)
    _add(derived, "IsBaseCalendar", "0")
    _add(derived, "BaseCalendarUID", "25")

    resources = _add(root, "Resources")
    r0 = _add(resources, "Resource")
    _add(r0, "UID", "0")
    _add(r0, "Name", "Null")

    r1 = _add(resources, "Resource")
    _add(r1, "UID", "51")
    _add(r1, "Name", res_name)
    _add(r1, "Type", "1")
    _add(r1, "EmailAddress", res_email)
    _add(r1, "Group", "Offshore Welding")
    _add(r1, "CalendarUID", "125")
    rates = _add(r1, "Rates")
    for table, std, ot in ((0, "62", "93"), (2, "85", "120")):
        rate = _add(rates, "Rate")
        _add(rate, "RatesFrom", "2025-01-01T00:00:00")
        _add(rate, "RatesTo", "2149-12-31T23:59:00")
        _add(rate, "RateTable", table)
        _add(rate, "StandardRate", std)
        _add(rate, "OvertimeRate", ot)
        _add(rate, "CostPerUse", "0")

    if extra_res_name:
        r2 = _add(resources, "Resource")
        _add(r2, "UID", "52")
        _add(r2, "Name", extra_res_name)
        _add(r2, "Type", "1")
        _add(r2, "Group", "QA Inspection")
        _add(r2, "CalendarUID", "25")
        rates2 = _add(r2, "Rates")
        rate2 = _add(rates2, "Rate")
        _add(rate2, "RatesFrom", "2025-01-01T00:00:00")
        _add(rate2, "RatesTo", "2149-12-31T23:59:00")
        _add(rate2, "RateTable", "0")
        _add(rate2, "StandardRate", "70")
        _add(rate2, "OvertimeRate", "105")
        _add(rate2, "CostPerUse", "0")

    tasks = _add(root, "Tasks")
    t0 = _add(tasks, "Task")
    _add(t0, "UID", "0")
    _add(t0, "ID", "0")
    _add(t0, "Name", project_name)
    _add(t0, "OutlineLevel", "0")
    _add(t0, "Summary", "1")
    _add(t0, "Start", "2026-07-01T07:00:00")
    _add(t0, "Finish", "2026-07-15T19:00:00")
    _add(t0, "Cost", "240000")

    t1 = _add(tasks, "Task")
    _add(t1, "UID", "1")
    _add(t1, "ID", "1")
    _add(t1, "Name", "Preparation Phase")
    _add(t1, "WBS", "1")
    _add(t1, "OutlineNumber", "1")
    _add(t1, "OutlineLevel", "1")
    _add(t1, "Summary", "1")
    _add(t1, "Start", "2026-07-01T07:00:00")
    _add(t1, "Finish", "2026-07-10T19:00:00")
    _add(t1, "Duration", "PT24H0M0S")

    t2 = _add(tasks, "Task")
    _add(t2, "UID", "2")
    _add(t2, "ID", "2")
    _add(t2, "Name", task2_name)
    _add(t2, "WBS", "1.1")
    _add(t2, "OutlineNumber", "1.1")
    _add(t2, "OutlineLevel", "2")
    _add(t2, "Summary", "0")
    _add(t2, "Start", "2026-07-02T07:00:00")
    _add(t2, "Finish", "2026-07-05T19:00:00")
    _add(t2, "Duration", "PT12H0M0S")
    _add(t2, "Work", "PT12H0M0S")
    _add(t2, "ActualWork", "PT6H0M0S")
    _add(t2, "RemainingWork", "PT6H0M0S")
    _add(t2, "PercentComplete", "50")
    _add(t2, "PercentWorkComplete", "50")
    _add(t2, "Cost", "74400")
    _add(t2, "ActualCost", "37200")
    _add(t2, "CalendarUID", "25")
    _add(t2, "Notes", "Check laser alignment tolerances before welding.")
    pl = _add(t2, "PredecessorLink")
    _add(pl, "PredecessorUID", "1")
    _add(pl, "Type", "1")
    _add(pl, "LinkLag", "600")  # 60 minutes
    t2_ea = _add(t2, "ExtendedAttribute")
    _add(t2_ea, "FieldID", "188743734")
    _add(t2_ea, "Value", "WP-SHAFT-01")
    t2_b = _add(t2, "Baseline")
    _add(t2_b, "Number", "0")
    _add(t2_b, "Cost", "70000")

    assigns = _add(root, "Assignments")
    a1 = _add(assigns, "Assignment")
    _add(a1, "UID", "10")
    _add(a1, "TaskUID", "2")
    _add(a1, "ResourceUID", "51")
    _add(a1, "Units", "1.0")
    _add(a1, "Work", "PT12H0M0S")
    _add(a1, "ActualWork", "PT6H0M0S")
    _add(a1, "RemainingWork", "PT6H0M0S")
    _add(a1, "PercentWorkComplete", "50")
    _add(a1, "CostRateTable", "2")
    _add(a1, "Cost", "74400")
    _add(a1, "ActualCost", "37200")

    if extra_res_name:
        a2 = _add(assigns, "Assignment")
        _add(a2, "UID", "11")
        _add(a2, "TaskUID", "2")
        _add(a2, "ResourceUID", "52")
        _add(a2, "Units", "0.5")
        _add(a2, "Work", "PT4H0M0S")
        _add(a2, "CostRateTable", "0")
        _add(a2, "Cost", "28000")

    return ET.tostring(root, encoding="utf-8")


def test_full_mpp_upload_update_and_export_roundtrip(client, db_session):
    """
    Verifies full upload/update synchronization and full MS Project Desktop export:
    - Importing a schedule persists custom calendars, custom resources + rate tables A-E,
      custom fields, tasks (with notes, calendar, predecessors, baselines, extended attrs),
      and task-to-resource assignments.
    - Updating the existing project via upload-schedule syncs newly added resources/tasks/assignments.
    - Exporting the project outputs all tasks, predecessor links, custom calendars, custom resources,
      rate tables, custom fields, and task resource assignments in valid MSPDI XML.
    """
    pm = db_session.query(PortalUserDB).filter(PortalUserDB.is_active == True).first()
    assert pm is not None

    # 1. Import new project with custom calendar, custom resource, tasks, and assignment
    resp = client.post(
        "/api/projects/import-mpp",
        data={"owner": pm.display_name, "calendar_id": "1"},
        files={"file": ("roundtrip_v1.xml", _build_full_roundtrip_xml(), "application/xml")},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    proj_id = data["id"]
    assert data["tasks_imported"] == 2
    assert data["assignments_imported"] == 1
    assert data["master_data_sync"]["calendars_created"] >= 1
    assert data["master_data_sync"]["resources_created"] >= 1

    # Verify project calendar was bound to the imported custom calendar
    db_session.expire_all()
    custom_cal = db_session.query(CalendarDB).filter(CalendarDB.name == "Offshore 12/7 Custom Cal").first()
    assert custom_cal is not None
    proj = db_session.query(ProjectDB).filter(ProjectDB.id == proj_id).first()
    assert proj.calendar_id == custom_cal.id
    custom_res = db_session.query(ResourceDB).filter(ResourceDB.email == "offshore.welder.z9@test.lt").first()
    assert custom_res is not None
    assert custom_res.base_calendar_id == custom_cal.id

    # 2. Update existing project with an additional custom resource, updated task name, and second assignment
    up = client.post(
        f"/api/projects/{proj_id}/upload-schedule",
        files={
            "file": (
                "roundtrip_v2.xml",
                _build_full_roundtrip_xml(
                    task2_name="Main Engine Shaft Alignment Rev2",
                    extra_res_name="QA Inspector Z9",
                ),
                "application/xml",
            )
        },
    )
    assert up.status_code == 200, up.text
    up_data = up.json()
    assert up_data["tasks_imported"] == 2
    assert up_data["assignments_imported"] == 2
    assert up_data["master_data_sync"]["resources_created"] >= 1

    # 3. Export project XML and verify ALL schedule data is exported for MS Project Desktop
    exp = client.get(f"/api/projects/{proj_id}/template/xml")
    assert exp.status_code == 200, exp.text
    root = ET.fromstring(exp.content)
    ns = {"p": NS}

    # Project Summary Task 0 must remain first, followed by stored tasks 1 and 2
    tasks = root.findall("p:Tasks/p:Task", ns)
    task_uids = [t.findtext("p:UID", namespaces=ns) for t in tasks]
    assert task_uids == ["0", "1", "2"]
    t2_el = tasks[2]
    assert t2_el.findtext("p:Name", namespaces=ns) == "Main Engine Shaft Alignment Rev2"
    assert t2_el.findtext("p:Notes", namespaces=ns) == "Check laser alignment tolerances before welding."
    assert t2_el.findtext("p:CalendarUID", namespaces=ns) == str(custom_cal.id)
    assert t2_el.findtext("p:PredecessorLink/p:PredecessorUID", namespaces=ns) == "1"
    assert t2_el.findtext("p:PredecessorLink/p:LinkLag", namespaces=ns) == "600"
    assert t2_el.findtext("p:Baseline/p:Cost", namespaces=ns) == "700.00"
    t2_ea_vals = {
        ea.findtext("p:FieldID", namespaces=ns): ea.findtext("p:Value", namespaces=ns)
        for ea in t2_el.findall("p:ExtendedAttribute", ns)
    }
    assert t2_ea_vals.get("188743734") == "WP-SHAFT-01"

    # Custom calendar + exception exported and selected as project CalendarUID
    assert root.findtext("p:CalendarUID", namespaces=ns) == str(custom_cal.id)
    cal_names = [c.findtext("p:Name", namespaces=ns) for c in root.findall("p:Calendars/p:Calendar", ns)]
    assert "Offshore 12/7 Custom Cal" in cal_names

    # Custom resources exported with contiguous Resource Sheet IDs and Rate Tables
    res_nodes = root.findall("p:Resources/p:Resource", ns)
    res_ids = [int(r.findtext("p:ID", namespaces=ns)) for r in res_nodes]
    assert res_ids == list(range(len(res_nodes)))
    res_names = [r.findtext("p:Name", namespaces=ns) for r in res_nodes]
    assert "Custom Offshore Welder Z9" in res_names
    assert "QA Inspector Z9" in res_names

    # Task-to-resource assignments exported with CostRateTable and Work
    task2_asgns = [
        a for a in root.findall("p:Assignments/p:Assignment", ns)
        if a.findtext("p:TaskUID", namespaces=ns) == "2"
    ]
    assert len(task2_asgns) == 2
    assert any(a.findtext("p:CostRateTable", namespaces=ns) == "2" for a in task2_asgns)
    assert any(a.findtext("p:Work", namespaces=ns) == "PT12H0M0S" for a in task2_asgns)

    # Re-parsing the exported XML succeeds cleanly
    reparsed = parse_project_xml(exp.content)
    assert len(reparsed["tasks"]) == 2
    assert len(reparsed["assignments"]) == 2
    assert any(t["name"] == "Main Engine Shaft Alignment Rev2" for t in reparsed["tasks"])
