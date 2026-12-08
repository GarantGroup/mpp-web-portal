"""
Unit tests for MS Project XML generator and schema compliance.
Verifies all Phase 0 architectural requirements.
"""

from datetime import date
import xml.etree.ElementTree as ET
import pytest

from backend.app.models.enums import (
    CustomFieldEntityEnum,
    CustomFieldTypeEnum,
    RateTableEnum,
    ResourceKindEnum,
    ResourceTypeEnum,
)
from backend.app.models.schemas import (
    CalendarException,
    CalendarModel,
    CostRateItem,
    CustomFieldDefinition,
    ProjectTemplateRequest,
    ResourceModel,
)
from backend.app.services.field_ids import (
    RESOURCE_FIELD_BASE,
    TASK_FIELD_BASE,
    get_field_id,
)
from backend.app.services.holiday_service import fetch_country_holidays, get_supported_countries
from backend.app.services.xml_generator import build_ms_project_xml


@pytest.fixture
def sample_data():
    calendar = CalendarModel(
        id=1,
        name="Lithuania Standard Calendar",
        country_code="LT",
        is_base_calendar=True,
        exceptions=[
            CalendarException(name="New Year", from_date=date(2026, 1, 1), to_date=date(2026, 1, 1), working=False),
            CalendarException(name="Labour Day", from_date=date(2026, 5, 1), to_date=date(2026, 5, 1), working=False),
        ],
    )
    calendars = {1: calendar}

    named_res = ResourceModel(
        id=101,
        guid="11111111-2222-3333-4444-555555555555",
        ad_upn="tomas.petraitis@enterprise.local",
        name="Tomas Petraitis",
        email="tomas.petraitis@enterprise.com",
        department="Engineering",
        resource_type=ResourceTypeEnum.WORK,
        resource_kind=ResourceKindEnum.NAMED,
        is_generic=False,
        is_active=True,
        base_calendar_id=1,
        rates=[
            CostRateItem(rate_table=RateTableEnum.A, standard_rate=45.00, overtime_rate=67.50, effective_date=date(2026, 1, 1)),
            CostRateItem(rate_table=RateTableEnum.B, standard_rate=55.00, overtime_rate=82.50, effective_date=date(2026, 1, 1)),
            CostRateItem(rate_table=RateTableEnum.C, standard_rate=75.00, overtime_rate=112.50, effective_date=date(2026, 1, 1)),
        ],
        custom_field_values={"Cost Center": "ENG-101"},
    )

    generic_res = ResourceModel(
        id=202,
        guid="99999999-8888-7777-6666-555555555555",
        name="Mechanic (generic)",
        resource_type=ResourceTypeEnum.WORK,
        resource_kind=ResourceKindEnum.GENERIC,
        is_generic=True,
        is_active=True,
        base_calendar_id=1,
        rates=[
            CostRateItem(rate_table=RateTableEnum.A, standard_rate=40.00, overtime_rate=60.00, effective_date=date(2026, 1, 1)),
        ],
    )

    inactive_res = ResourceModel(
        id=303,
        guid="00000000-0000-0000-0000-000000000303",
        name="Former Employee",
        resource_type=ResourceTypeEnum.WORK,
        resource_kind=ResourceKindEnum.NAMED,
        is_generic=False,
        is_active=False,  # Soft-deleted
        base_calendar_id=1,
    )

    cost_res = ResourceModel(
        id=404,
        guid="00000000-0000-0000-0000-000000000404",
        name="Travel Expenses",
        resource_type=ResourceTypeEnum.COST,  # Must map to Type 0 + IsCostResource 1
        resource_kind=ResourceKindEnum.NAMED,
        is_generic=False,
        is_active=True,
        base_calendar_id=1,
    )

    resources = {101: named_res, 202: generic_res, 303: inactive_res, 404: cost_res}

    req = ProjectTemplateRequest(
        project_id=1,
        project_guid="aaaa-bbbb-cccc-dddd",
        project_erp_number="26-0537",
        project_title="26-0537 LA MANCHA KNUTSEN - assistance to Burckhardt",
        company_name="Enterprise Global",
        start_date=date(2026, 8, 25),
        calendar_id=1,
        selected_resource_ids=[101, 202, 303, 404],
        budget_cost=332459.00,
        custom_fields=[
            CustomFieldDefinition(field_name="Cost Center", entity=CustomFieldEntityEnum.RESOURCE, slot_number=1, alias="Cost Center"),
            CustomFieldDefinition(field_name="ERP Project Number", entity=CustomFieldEntityEnum.PROJECT, slot_number=1, alias="ERP Project Number"),
        ],
        project_custom_values={"ERP Project Number": "26-0537"},
    )

    return {"calendars": calendars, "resources": resources, "req": req}


def test_build_ms_project_xml_valid_structure(sample_data):
    xml_str = build_ms_project_xml(sample_data["req"], sample_data["calendars"], sample_data["resources"])
    assert xml_str.startswith("<?xml")

    # Strip XML namespace for clean assert checks
    root = ET.fromstring(xml_str)
    ns = {"p": "http://schemas.microsoft.com/project"}

    # Top-level project properties
    assert root.find("p:SaveVersion", ns).text == "14"
    assert root.find("p:Name", ns).text == "26-0537 LA MANCHA KNUTSEN - assistance to Burckhardt"
    assert root.find("p:CurrencyCode", ns).text == "EUR"
    assert root.find("p:ScheduleFromStart", ns).text == "1"


def test_exported_elements_follow_mspdi_schema_order(sample_data):
    """MS Project Desktop refuses to open MSPDI files whose child elements violate the schema sequence."""
    from datetime import datetime
    from backend.app.models.schemas import (
        ProjectAssignmentExportModel,
        ProjectTaskExportModel,
        TaskPredecessorModel,
    )
    from backend.app.services.xml_generator import MSPDI_ELEMENT_ORDER

    dt = datetime(2026, 8, 25, 8, 0)
    req = sample_data["req"].model_copy(update={
        "budget_work_hours": 120.0,
        "tasks": [
            ProjectTaskExportModel(task_uid=1, task_id=1, name="Phase", is_summary=True, start_date=dt, finish_date=dt),
            ProjectTaskExportModel(
                task_uid=2, task_id=2, name="Work", outline_level=2, start_date=dt, finish_date=dt,
                actual_start=dt, actual_finish=dt, actual_work_hours=4, remaining_work_hours=4, fixed_cost=10,
                constraint_type=4, constraint_date=dt, deadline=dt, calendar_uid=1, notes="n",
                baseline_cost=5, baseline_start=dt, predecessors=[TaskPredecessorModel(predecessor_uid=1)],
            ),
        ],
        "assignments": [
            ProjectAssignmentExportModel(
                assignment_uid=5, task_uid=2, resource_uid=101, work_hours=8, actual_work_hours=4,
                remaining_work_hours=4, cost=2, actual_cost=1, baseline_cost=3, start_date=dt, finish_date=dt,
            )
        ],
    })
    root = ET.fromstring(build_ms_project_xml(req, sample_data["calendars"], sample_data["resources"]))
    prefix = "{http://schemas.microsoft.com/project}"

    checked = 0
    for tag, sequence in MSPDI_ELEMENT_ORDER.items():
        for el in root.iter(prefix + tag):
            child_tags = [c.tag.replace(prefix, "") for c in el]
            assert all(t in sequence for t in child_tags), f"{tag}: unknown child in {child_tags}"
            positions = [sequence.index(t) for t in child_tags]
            assert positions == sorted(positions), f"{tag} children out of MSPDI order: {child_tags}"
            checked += 1
    assert checked > 10


def test_project_summary_task_uid_0(sample_data):
    xml_str = build_ms_project_xml(sample_data["req"], sample_data["calendars"], sample_data["resources"])
    root = ET.fromstring(xml_str)
    ns = {"p": "http://schemas.microsoft.com/project"}

    summary_task = root.find("p:Tasks/p:Task[p:UID='0']", ns)
    assert summary_task is not None
    assert summary_task.find("p:ID", ns).text == "0"
    assert summary_task.find("p:Summary", ns).text == "1"
    assert summary_task.find("p:OutlineNumber", ns).text == "0"
    assert summary_task.find("p:OutlineLevel", ns).text == "0"

    # Project-level custom field value
    ext_val = summary_task.find("p:ExtendedAttribute/p:Value", ns)
    assert ext_val is not None
    assert ext_val.text == "26-0537"


def test_budget_resource_and_assignment_on_task_0(sample_data):
    xml_str = build_ms_project_xml(sample_data["req"], sample_data["calendars"], sample_data["resources"])
    root = ET.fromstring(xml_str)
    ns = {"p": "http://schemas.microsoft.com/project"}

    # Budget Resource must be a Cost resource (Type=0 + IsCostResource=1, as MS Project expects) with IsBudget=1
    budget_res = root.find("p:Resources/p:Resource[p:UID='9999']", ns)
    assert budget_res is not None
    assert budget_res.find("p:Type", ns).text == "0"
    assert budget_res.find("p:IsBudget", ns).text == "1"
    assert budget_res.find("p:IsCostResource", ns).text == "1"

    # Budget Assignment must link TaskUID 0 to Budget Resource UID 9999 with BudgetCost
    budget_assign = root.find("p:Assignments/p:Assignment[p:TaskUID='0']", ns)
    assert budget_assign is not None
    assert budget_assign.find("p:ResourceUID", ns).text == "9999"
    assert budget_assign.find("p:BudgetCost", ns).text == "332459.00"
    # Standard Cost element should NOT be present on budget assignment
    assert budget_assign.find("p:Cost", ns) is None


def test_base_calendar_weekdays_and_exceptions(sample_data):
    xml_str = build_ms_project_xml(sample_data["req"], sample_data["calendars"], sample_data["resources"])
    root = ET.fromstring(xml_str)
    ns = {"p": "http://schemas.microsoft.com/project"}

    assert xml_str.startswith('<?xml version="1.0" encoding="UTF-8"?>')

    cal = root.find("p:Calendars/p:Calendar[p:UID='1']", ns)
    assert cal is not None
    assert cal.find("p:IsBaseCalendar", ns).text == "1"
    assert cal.find("p:IsBaselineCalendar", ns).text == "0"
    assert cal.find("p:BaseCalendarUID", ns) is None  # Base calendars must NOT have BaseCalendarUID in MSPDI schema

    # Derived resource calendar (UID 1101) must have IsBaseCalendar=0 and valid BaseCalendarUID
    res_cal = root.find("p:Calendars/p:Calendar[p:UID='1101']", ns)
    assert res_cal is not None
    assert res_cal.find("p:IsBaseCalendar", ns).text == "0"
    assert res_cal.find("p:IsBaselineCalendar", ns).text == "0"
    assert res_cal.find("p:BaseCalendarUID", ns).text == "1"

    # WeekDays
    weekdays = cal.findall("p:WeekDays/p:WeekDay", ns)
    assert len(weekdays) == 7

    # Monday (DayType 2) should be working with 2 shifts
    monday = next(wd for wd in weekdays if wd.find("p:DayType", ns).text == "2")
    assert monday.find("p:DayWorking", ns).text == "1"
    shifts = monday.findall("p:WorkingTimes/p:WorkingTime", ns)
    assert len(shifts) == 2
    assert shifts[0].find("p:FromTime", ns).text == "08:00:00"
    assert shifts[0].find("p:ToTime", ns).text == "12:00:00"
    assert shifts[1].find("p:FromTime", ns).text == "13:00:00"
    assert shifts[1].find("p:ToTime", ns).text == "17:00:00"

    # Exceptions nested in TimePeriod
    exceptions = cal.findall("p:Exceptions/p:Exception", ns)
    assert len(exceptions) == 2
    for exc in exceptions:
        tp = exc.find("p:TimePeriod", ns)
        assert tp is not None
        assert tp.find("p:FromDate", ns) is not None
        assert tp.find("p:ToDate", ns) is not None
        assert exc.find("p:Occurrences", ns).text == "1"
        assert exc.find("p:DayWorking", ns).text == "0"


def test_resource_types_and_generic_flags(sample_data):
    xml_str = build_ms_project_xml(sample_data["req"], sample_data["calendars"], sample_data["resources"])
    root = ET.fromstring(xml_str)
    ns = {"p": "http://schemas.microsoft.com/project"}

    # Named resource (UID 101)
    named = root.find("p:Resources/p:Resource[p:UID='101']", ns)
    assert named is not None
    assert named.find("p:Type", ns).text == "1"  # Work
    assert named.find("p:IsGeneric", ns).text == "0"
    assert named.find("p:GUID", ns).text == "11111111-2222-3333-4444-555555555555"

    # Generic resource (UID 202)
    generic = root.find("p:Resources/p:Resource[p:UID='202']", ns)
    assert generic is not None
    assert generic.find("p:Type", ns).text == "1"
    assert generic.find("p:IsGeneric", ns).text == "1"

    # Cost resource (UID 404): MS Project opens Type=2 as Work, so Cost is Type=0 + IsCostResource=1
    cost_res = root.find("p:Resources/p:Resource[p:UID='404']", ns)
    assert cost_res is not None
    assert cost_res.find("p:Type", ns).text == "0"
    assert cost_res.find("p:IsCostResource", ns).text == "1"

    # Inactive resource (UID 303) must NOT appear in new template (soft-delete rule)
    inactive = root.find("p:Resources/p:Resource[p:UID='303']", ns)
    assert inactive is None

    # Contiguous 1-based row <ID> values on Resource Sheet (no gaps or 9999 jumps before active resources)
    all_resources = root.findall("p:Resources/p:Resource", ns)
    ids = [int(r.find("p:ID", ns).text) for r in all_resources]
    assert ids == list(range(len(all_resources))), f"Expected contiguous Resource Sheet IDs 0..N, got {ids}"

    # Work resource must include MaxUnits and top-level StandardRate for Resource Sheet display
    assert named.find("p:MaxUnits", ns).text == "1.00"
    assert named.find("p:StandardRate", ns).text == "45.00"
    assert named.find("p:OvertimeRate", ns).text == "67.50"


def test_rate_tables_chronology_and_indices(sample_data):
    xml_str = build_ms_project_xml(sample_data["req"], sample_data["calendars"], sample_data["resources"])
    root = ET.fromstring(xml_str)
    ns = {"p": "http://schemas.microsoft.com/project"}

    named = root.find("p:Resources/p:Resource[p:UID='101']", ns)
    rates = named.findall("p:Rates/p:Rate", ns)
    assert len(rates) == 3

    # Table A (index 0)
    assert rates[0].find("p:RateTable", ns).text == "0"
    assert rates[0].find("p:StandardRate", ns).text == "45.00"
    assert rates[0].find("p:StandardRateFormat", ns).text == "2"

    # Table B (index 1)
    assert rates[1].find("p:RateTable", ns).text == "1"
    assert rates[1].find("p:StandardRate", ns).text == "55.00"

    # Table C (index 2)
    assert rates[2].find("p:RateTable", ns).text == "2"
    assert rates[2].find("p:StandardRate", ns).text == "75.00"


def test_rate_periods_are_contiguous_and_never_inverted(sample_data):
    """Imported rate history (undated first period) plus portal-added rates must form a valid MS Project timeline."""
    res = sample_data["resources"][101].model_copy(update={"rates": [
        CostRateItem(rate_table=RateTableEnum.A, standard_rate=17.0, effective_date=None, rates_to=date(2024, 2, 1)),
        CostRateItem(rate_table=RateTableEnum.A, standard_rate=30.0, effective_date=date(2024, 2, 1), rates_to=date(2025, 7, 1)),
        CostRateItem(rate_table=RateTableEnum.A, standard_rate=32.0, effective_date=date(2025, 7, 1)),
        CostRateItem(rate_table=RateTableEnum.A, standard_rate=32.0, effective_date=date(2026, 12, 4)),
        CostRateItem(rate_table=RateTableEnum.C, standard_rate=70.0, effective_date=date(2026, 1, 1)),
        CostRateItem(rate_table=RateTableEnum.C, standard_rate=71.0, effective_date=date(2026, 1, 1)),
    ]})
    resources = {**sample_data["resources"], 101: res}
    root = ET.fromstring(build_ms_project_xml(sample_data["req"], sample_data["calendars"], resources))
    ns = {"p": "http://schemas.microsoft.com/project"}

    by_table = {}
    for r in root.findall("p:Resources/p:Resource[p:UID='101']/p:Rates/p:Rate", ns):
        by_table.setdefault(r.findtext("p:RateTable", namespaces=ns), []).append(
            (r.findtext("p:RatesFrom", namespaces=ns), r.findtext("p:RatesTo", namespaces=ns), r.findtext("p:StandardRate", namespaces=ns))
        )

    assert by_table["0"] == [
        ("1984-01-01T00:00:00", "2024-02-01T00:00:00", "17.00"),
        ("2024-02-01T00:00:00", "2025-07-01T00:00:00", "30.00"),
        ("2025-07-01T00:00:00", "2026-12-04T00:00:00", "32.00"),
        ("2026-12-04T00:00:00", "2049-12-31T23:59:59", "32.00"),
    ]
    # Duplicate effective date in one table collapses to a single period (last wins)
    assert by_table["2"] == [("2026-01-01T00:00:00", "2049-12-31T23:59:59", "71.00")]
    for periods in by_table.values():
        assert all(f < t for f, t, _ in periods)


def test_enterprise_custom_fields_are_not_exported(sample_data):
    """Project Online enterprise fields make MS Project Desktop refuse the file, so they are left out."""
    from backend.app.models.schemas import ProjectTaskExportModel, TaskExtendedAttributeModel

    enterprise = [
        CustomFieldDefinition(field_id="188776449", field_name="Enterprise Custom Field 2", alias="Health"),
        CustomFieldDefinition(field_id="190873600", field_name="Enterprise Custom Field 1", alias="Project Departments"),
        CustomFieldDefinition(field_id="205521540", field_name="Enterprise RBS", alias="RBS"),
        CustomFieldDefinition(field_id="205553664", field_name="Enterprise Custom Field 1", alias="Team Name"),
    ]
    req = sample_data["req"].model_copy(update={
        "custom_fields": sample_data["req"].custom_fields + enterprise,
        "tasks": [ProjectTaskExportModel(task_uid=1, task_id=1, name="T", extended_attributes=[
            TaskExtendedAttributeModel(field_id="188776449", value="Green"),
            TaskExtendedAttributeModel(field_id="188743734", value="WP-01"),
        ])],
    })
    root = ET.fromstring(build_ms_project_xml(req, sample_data["calendars"], sample_data["resources"]))
    ns = {"p": "http://schemas.microsoft.com/project"}

    declared = {e.findtext("p:FieldID", namespaces=ns) for e in root.findall("p:ExtendedAttributes/p:ExtendedAttribute", ns)}
    assert declared.isdisjoint({"188776449", "190873600", "205521540", "205553664"})
    assert {"188743731", "205520904"} <= declared  # regular portal fields stay

    task_vals = [e.findtext("p:FieldID", namespaces=ns) for e in root.findall("p:Tasks/p:Task[p:UID='1']/p:ExtendedAttribute", ns)]
    assert task_vals == ["188743734"]


def test_field_id_calculations():
    # Task Text1
    fid_task_text1, name1 = get_field_id(CustomFieldEntityEnum.TASK, CustomFieldTypeEnum.TEXT, 1)
    assert fid_task_text1 == "188743731"
    assert name1 == "Text1"

    # Resource Text1
    fid_res_text1, name2 = get_field_id(CustomFieldEntityEnum.RESOURCE, CustomFieldTypeEnum.TEXT, 1)
    assert fid_res_text1 == "205520904"
    assert name2 == "Text1"


def test_holiday_service_multi_country():
    countries = get_supported_countries()
    assert "LT" in countries
    assert "NO" in countries

    lt_holidays = fetch_country_holidays("LT", [2026])
    assert len(lt_holidays) > 0
    assert any("Labour" in h["name"] or "Tarptautinė darbo diena" in h["name"] or "Labour Day" in h["name"] for h in lt_holidays)

    no_holidays = fetch_country_holidays("NO", [2026])
    assert len(no_holidays) > 0
    assert any("17" in str(h["from_date"]) for h in no_holidays)


def test_cost_resources_round_trip_as_cost_type_through_mpxj(sample_data, tmp_path):
    """
    The 'Project Budget' resource (UID 9999) and portal Cost resources must be read back as COST
    resources by MPXJ (same interpretation as MS Project), not as Work resources.
    """
    from backend.app.services.mpxj_parser import _init_mpxj

    if not _init_mpxj():
        pytest.skip("JVM not available for MPXJ")
    import jpype

    xml_path = tmp_path / "cost_round_trip.xml"
    xml_path.write_text(
        build_ms_project_xml(sample_data["req"], sample_data["calendars"], sample_data["resources"]),
        encoding="utf-8",
    )
    project = jpype.JClass("org.mpxj.reader.UniversalProjectReader")().read(str(xml_path))
    types = {}
    for i in range(project.getResources().size()):
        r = project.getResources().get(i)
        if r.getUniqueID() is not None:
            types[int(str(r.getUniqueID()))] = str(r.getType())
    assert types[9999] == "COST"
    assert types[404] == "COST"
    assert types[101] == "WORK"
