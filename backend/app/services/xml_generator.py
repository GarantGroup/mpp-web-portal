"""
Robust, standards-compliant Microsoft Project XML (MSPDI) Generator.
Conforms strictly to Microsoft Project XML Data Interchange Schema (http://schemas.microsoft.com/project).
Addresses all architectural constraints:
- Stable resource UIDs & GUIDs
- Correct Resource Type (Work=1, Material=0, Cost=2)
- Rate Tables A-E with chronological ordering and dated periods
- Valid Base Calendar with WeekDays working hours
- Calendar exceptions nested inside <TimePeriod>
- Dedicated Budget Resource (Cost: <Type>0</Type> + <IsCostResource>1</IsCostResource>, <IsBudget>1</IsBudget>) assigned to Task 0 via <BudgetCost>
- Proper ExtendedAttribute FieldIDs for Task, Resource, and Project entities
- Correct canonical top-level XML element sequence
"""

from datetime import date, datetime, time
from typing import Dict, List, Optional
import xml.etree.ElementTree as ET
from xml.dom import minidom

from backend.app.models.enums import (
    CustomFieldEntityEnum,
    CustomFieldTypeEnum,
    RateTableEnum,
    ResourceTypeEnum,
)
from backend.app.models.schemas import (
    CalendarModel,
    CustomFieldDefinition,
    ProjectTemplateRequest,
    ResourceModel,
)
from backend.app.services.field_ids import get_field_id

# Rate table mapping: A -> 0, B -> 1, C -> 2, D -> 3, E -> 4
RATE_TABLE_MAP: Dict[RateTableEnum, int] = {
    RateTableEnum.A: 0,
    RateTableEnum.B: 1,
    RateTableEnum.C: 2,
    RateTableEnum.D: 3,
    RateTableEnum.E: 4,
}

# Resource type mapping: Material -> 0, Work -> 1, Cost -> 2
RESOURCE_TYPE_MAP: Dict[ResourceTypeEnum, int] = {
    ResourceTypeEnum.MATERIAL: 0,
    ResourceTypeEnum.WORK: 1,
    ResourceTypeEnum.COST: 2,
}

# Canonical MSPDI <xs:sequence> child element order (http://schemas.microsoft.com/project).
# MS Project Desktop validates element order and refuses to open files where it is violated.
MSPDI_ELEMENT_ORDER: Dict[str, List[str]] = {
    "Task": (
        "UID GUID ID Name Active Manual Type IsNull CreateDate Contact WBS WBSLevel OutlineNumber "
        "OutlineLevel Priority Start Finish Duration DurationFormat Work Stop Resume ResumeValid EffortDriven "
        "Recurring OverAllocated Estimated Milestone Summary DisplayAsSummary Critical IsSubproject "
        "IsSubprojectReadOnly SubprojectName ExternalTask ExternalTaskProject EarlyStart EarlyFinish "
        "LateStart LateFinish StartVariance FinishVariance WorkVariance FreeSlack TotalSlack StartSlack "
        "FinishSlack FixedCost FixedCostAccrual PercentComplete PercentWorkComplete Cost OvertimeCost "
        "OvertimeWork ActualStart ActualFinish ActualDuration ActualCost ActualOvertimeCost ActualWork "
        "ActualOvertimeWork RegularWork RemainingDuration RemainingCost RemainingWork RemainingOvertimeCost "
        "RemainingOvertimeWork ACWP CV ConstraintType CalendarUID ConstraintDate Deadline LevelAssignments "
        "LevelingCanSplit LevelingDelay LevelingDelayFormat PreLeveledStart PreLeveledFinish Hyperlink "
        "HyperlinkAddress HyperlinkSubAddress IgnoreResourceCalendar Notes HideBar Rollup BCWS BCWP "
        "PhysicalPercentComplete EarnedValueMethod PredecessorLink ActualWorkProtected "
        "ActualOvertimeWorkProtected ExtendedAttribute Baseline OutlineCode IsPublished StatusManager "
        "CommitmentStart CommitmentFinish CommitmentType StartText FinishText DurationText ManualStart "
        "ManualFinish ManualDuration"
    ).split(),
    "Resource": (
        "UID GUID ID Name Type IsNull Initials Phonetics NTAccount MaterialLabel Code Group WorkGroup "
        "EmailAddress Hyperlink HyperlinkAddress HyperlinkSubAddress MaxUnits PeakUnits OverAllocated "
        "AvailableFrom AvailableTo Start Finish CanLevel AccrueAt Work RegularWork OvertimeWork ActualWork "
        "RemainingWork ActualOvertimeWork RemainingOvertimeWork PercentWorkComplete StandardRate "
        "StandardRateFormat Cost OvertimeRate OvertimeRateFormat OvertimeCost CostPerUse ActualCost "
        "ActualOvertimeCost RemainingCost RemainingOvertimeCost WorkVariance CostVariance SV CV ACWP "
        "CalendarUID Notes BCWS BCWP IsGeneric IsInactive IsEnterprise BookingType ActualWorkProtected "
        "ActualOvertimeWorkProtected ActiveDirectoryGUID CreationDate ExtendedAttribute Baseline OutlineCode "
        "CostCenter IsCostResource AssnOwner AssnOwnerGuid IsBudget AvailabilityPeriods Rates"
    ).split(),
    "Assignment": (
        "UID GUID TaskUID ResourceUID PercentWorkComplete ActualCost ActualFinish ActualOvertimeCost "
        "ActualOvertimeWork ActualStart ActualWork ACWP Confirmed Cost CostRateTable CostVariance CV Delay "
        "Finish FinishVariance Hyperlink HyperlinkAddress HyperlinkSubAddress WorkVariance HasFixedRateUnits "
        "FixedMaterial LevelingDelay LevelingDelayFormat LinkedFields Milestone Notes Overallocated "
        "OvertimeCost OvertimeWork PeakUnits RateScale RegularWork RemainingCost RemainingOvertimeCost "
        "RemainingOvertimeWork RemainingWork ResponsePending Start Stop Resume StartVariance Summary SV Units "
        "UpdateNeeded VAC Work WorkContour BCWS BCWP BookingType ActualWorkProtected "
        "ActualOvertimeWorkProtected CreationDate AssnOwner AssnOwnerGuid BudgetCost BudgetWork "
        "ExtendedAttribute Baseline"
    ).split(),
    "PredecessorLink": "PredecessorUID Type CrossProject CrossProjectName LinkLag LagFormat".split(),
    "Baseline": "Number Start Finish Work Cost BCWS BCWP".split(),
}


def _apply_mspdi_element_order(root: ET.Element) -> None:
    """Stable-sorts child elements of Task/Resource/Assignment (and nested links/baselines) into schema order."""
    for tag, sequence in MSPDI_ELEMENT_ORDER.items():
        rank = {name: idx for idx, name in enumerate(sequence)}
        for el in root.iter(tag):
            el[:] = sorted(el, key=lambda child: rank.get(child.tag, len(rank)))


def compute_calendar_metrics(cal: Optional[CalendarModel]):
    """
    Derives project-level calendar headers from the calendar's weekday shift schedule
    and MS Project Schedule Options (Hours per day, Hours per week, Days per month).
    """
    default_start = "08:00:00"
    default_finish = "17:00:00"
    minutes_per_day = 480
    minutes_per_week = 2400
    days_per_month = 20

    if not cal:
        return default_start, default_finish, minutes_per_day, minutes_per_week, days_per_month

    active_starts = []
    active_finishes = []
    total_weekly_minutes = 0
    working_days_count = 0
    daily_minutes_list = []

    for wd in (cal.weekdays or []):
        if wd.day_working and wd.working_times:
            working_days_count += 1
            day_mins = 0
            for shift in wd.working_times:
                active_starts.append(shift.from_time)
                active_finishes.append(shift.to_time)
                try:
                    t_from = datetime.strptime(shift.from_time, "%H:%M:%S")
                    t_to = datetime.strptime(shift.to_time, "%H:%M:%S")
                    diff = int((t_to - t_from).total_seconds() / 60)
                    if diff > 0:
                        day_mins += diff
                except Exception:
                    pass
            daily_minutes_list.append(day_mins)
            total_weekly_minutes += day_mins

    if active_starts:
        default_start = min(active_starts)
    if active_finishes:
        default_finish = max(active_finishes)

    if total_weekly_minutes > 0:
        minutes_per_week = total_weekly_minutes
        if daily_minutes_list and len(set(daily_minutes_list)) == 1:
            minutes_per_day = daily_minutes_list[0]
        else:
            minutes_per_day = int(round(total_weekly_minutes / working_days_count)) if working_days_count > 0 else 480

        # MS Project standard DaysPerMonth conversion by working days per week
        if working_days_count == 5:
            days_per_month = 20
        elif working_days_count == 6:
            days_per_month = 24
        elif working_days_count == 7:
            days_per_month = 30
        elif working_days_count > 0:
            days_per_month = working_days_count * 4

    # Honor explicit MS Project Schedule Options on the calendar when customized
    cal_hpd = getattr(cal, "hours_per_day", None)
    cal_hpw = getattr(cal, "hours_per_week", None)
    cal_dpm = getattr(cal, "days_per_month", None)
    if cal_hpd is not None and cal_hpw is not None and cal_dpm is not None:
        if (cal_hpd, cal_hpw, cal_dpm) != (8.0, 40.0, 20) or total_weekly_minutes == 0:
            minutes_per_day = int(round(cal_hpd * 60))
            minutes_per_week = int(round(cal_hpw * 60))
            days_per_month = int(cal_dpm)

    return default_start, default_finish, minutes_per_day, minutes_per_week, days_per_month


def _is_enterprise_field(field_id, field_name: Optional[str] = None) -> bool:
    """
    Project Online / Server enterprise fields (FieldID offset >= 0x8000, or built-ins such as Enterprise RBS)
    only exist on a Project Server; MS Project Desktop refuses local MSPDI files that declare them.
    """
    try:
        if int(field_id) & 0xFFFF >= 0x8000:
            return True
    except (TypeError, ValueError):
        pass
    return bool(field_name) and field_name.strip().lower().startswith("enterprise")


RATE_EPOCH_ISO = "1984-01-01T00:00:00"  # MS Project start of the first rate period
RATE_OPEN_END_ISO = "2049-12-31T23:59:59"


def _build_rate_periods(rates):
    """
    Builds a valid MS Project rate timeline per Cost Rate Table: periods sorted by effective date,
    one period per effective date (last wins), no overlaps, each ending where the next one starts,
    the first undated period starting at the MS Project epoch and the last one open-ended.
    MS Project refuses files whose rate periods overlap or end before they start.
    Returns (rate, table_index, rates_from_iso, rates_to_iso) sorted by (from, table).
    """
    by_table: Dict[int, Dict[date, object]] = {}
    for rate in rates:
        table_idx = RATE_TABLE_MAP.get(rate.rate_table, 0)
        by_table.setdefault(table_idx, {})[rate.effective_date or date.min] = rate

    periods = []
    for table_idx, by_date in by_table.items():
        starts = sorted(by_date)
        for i, start in enumerate(starts):
            from_iso = RATE_EPOCH_ISO if start == date.min else f"{start.isoformat()}T00:00:00"
            to_iso = f"{starts[i + 1].isoformat()}T00:00:00" if i + 1 < len(starts) else RATE_OPEN_END_ISO
            periods.append((by_date[start], table_idx, from_iso, to_iso))
    return sorted(periods, key=lambda p: (p[2], p[1]))


def _format_iso_duration(hours: float) -> str:
    """Formats hours as an MSPDI ISO-8601 duration string (e.g. PT8H30M0S)."""
    if not hours or hours <= 0:
        return "PT0H0M0S"
    total_seconds = int(round(hours * 3600))
    h, rem = divmod(total_seconds, 3600)
    m, s = divmod(rem, 60)
    return f"PT{h}H{m}M{s}S"


def _format_iso_dt(dt: Optional[datetime], fallback: str) -> str:
    if dt is None:
        return fallback
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def build_ms_project_xml(
    template_req: ProjectTemplateRequest,
    calendars: Dict[int, CalendarModel],
    resources: Dict[int, ResourceModel],
) -> str:
    """
    Builds a fully compliant MS Project XML document.
    Exports project header, custom fields, calendars, Project Summary Task 0,
    any stored project tasks (with predecessors, constraints, baselines, notes, extended attributes),
    resources (with Rate Tables A-E), and assignments (budget + task resource assignments).
    """
    ns = "http://schemas.microsoft.com/project"
    root = ET.Element("Project", xmlns=ns)

    selected_cal = calendars.get(template_req.calendar_id)
    if not selected_cal:
        selected_cal = list(calendars.values())[0] if calendars else CalendarModel(
            id=1, name="Standard Enterprise Calendar"
        )

    def_start, def_finish, mins_day, mins_week, days_month = compute_calendar_metrics(selected_cal)

    # 1. Project Header Elements (Strict Canonical Sequence)
    now_iso = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    start_iso = f"{template_req.start_date.isoformat()}T{def_start}"

    task_finishes = [t.finish_date for t in (template_req.tasks or []) if t.finish_date is not None]
    if task_finishes:
        project_finish_iso = max(task_finishes).strftime("%Y-%m-%dT%H:%M:%S")
    elif template_req.finish_date:
        project_finish_iso = f"{template_req.finish_date.isoformat()}T{def_finish}"
    else:
        project_finish_iso = start_iso

    ET.SubElement(root, "SaveVersion").text = "14"  # Project 2010/2013/2016/2019/M365
    ET.SubElement(root, "Name").text = template_req.project_title
    ET.SubElement(root, "Title").text = template_req.project_title
    ET.SubElement(root, "Company").text = template_req.company_name or "Enterprise Global"
    ET.SubElement(root, "Author").text = "MS Project Centralized Resource Hub"
    ET.SubElement(root, "CreationDate").text = now_iso
    ET.SubElement(root, "LastSaved").text = now_iso
    ET.SubElement(root, "ScheduleFromStart").text = "1"
    ET.SubElement(root, "StartDate").text = start_iso
    ET.SubElement(root, "FinishDate").text = project_finish_iso
    ET.SubElement(root, "FYStartDate").text = "1"
    ET.SubElement(root, "CriticalSlackLimit").text = "0"
    ET.SubElement(root, "CurrencyDigits").text = "2"
    ET.SubElement(root, "CurrencySymbol").text = "€"
    ET.SubElement(root, "CurrencyCode").text = "EUR"
    ET.SubElement(root, "CurrencySymbolPosition").text = "3"  # e.g., 100 €
    ET.SubElement(root, "CalendarUID").text = str(selected_cal.id)
    ET.SubElement(root, "DefaultStartTime").text = def_start
    ET.SubElement(root, "DefaultFinishTime").text = def_finish
    ET.SubElement(root, "MinutesPerDay").text = str(mins_day)
    ET.SubElement(root, "MinutesPerWeek").text = str(mins_week)
    ET.SubElement(root, "DaysPerMonth").text = str(days_month)
    ET.SubElement(root, "DefaultTaskType").text = "0"
    ET.SubElement(root, "DefaultFixedCostAccrual").text = "3"
    ET.SubElement(root, "DefaultStandardRate").text = "0"
    ET.SubElement(root, "DefaultOvertimeRate").text = "0"
    ET.SubElement(root, "DurationFormat").text = "7"  # Days
    ET.SubElement(root, "WorkFormat").text = "2"      # Hours
    ET.SubElement(root, "EditableActualCosts").text = "0"
    ET.SubElement(root, "HonorConstraints").text = "0"
    ET.SubElement(root, "InsertedProjectsLikeSummary").text = "1"
    ET.SubElement(root, "MultipleCriticalPaths").text = "0"
    ET.SubElement(root, "NewTasksEffortDriven").text = "1"
    ET.SubElement(root, "NewTasksEstimated").text = "1"
    ET.SubElement(root, "SplitsInProgressTasks").text = "1"
    ET.SubElement(root, "SpreadActualCost").text = "0"
    ET.SubElement(root, "SpreadPercentComplete").text = "0"
    ET.SubElement(root, "TaskUpdatesResource").text = "1"
    ET.SubElement(root, "FiscalYearStart").text = "0"
    ET.SubElement(root, "WeekStartDay").text = "1"  # Monday = 1
    ET.SubElement(root, "MoveCompletedEndsBack").text = "0"
    ET.SubElement(root, "MoveRemainingStartsBack").text = "0"
    ET.SubElement(root, "MoveRemainingStartsForward").text = "0"
    ET.SubElement(root, "MoveCompletedEndsForward").text = "0"
    ET.SubElement(root, "BaselineForEarnedValue").text = "0"
    ET.SubElement(root, "AutoAddNewResourcesAndTasks").text = "1"

    # 2. Extended Attributes (Custom Field Definitions)
    ext_attrs_el = ET.SubElement(root, "ExtendedAttributes")
    defined_field_ids = set()
    enterprise_field_ids = set()
    for cf in template_req.custom_fields:
        field_id = cf.field_id
        field_name = cf.field_name
        if not field_id:
            field_id, internal_name = get_field_id(cf.entity, cf.field_type, cf.slot_number)
            if not field_name:
                field_name = internal_name
        if _is_enterprise_field(field_id, field_name):
            enterprise_field_ids.add(str(field_id))
            continue

        defined_field_ids.add(str(field_id))
        ext_attr = ET.SubElement(ext_attrs_el, "ExtendedAttribute")
        ET.SubElement(ext_attr, "FieldID").text = str(field_id)
        ET.SubElement(ext_attr, "FieldName").text = field_name
        ET.SubElement(ext_attr, "Alias").text = cf.alias or field_name

    # Technical project identifier field (Task Text30 = 188744016) for linking exported schedules to portal projects
    if template_req.project_guid and "188744016" not in defined_field_ids:
        tech_attr = ET.SubElement(ext_attrs_el, "ExtendedAttribute")
        ET.SubElement(tech_attr, "FieldID").text = "188744016"
        ET.SubElement(tech_attr, "FieldName").text = "Text30"
        ET.SubElement(tech_attr, "Alias").text = "PortalProjectGUID"

    # 3. Calendars Definition
    calendars_el = ET.SubElement(root, "Calendars")

    # Write Base Calendars (All Active Enterprise Calendars + any calendars referenced by tasks/resources, project calendar first)
    all_active = [c for c in calendars.values() if getattr(c, "is_active", True)]
    active_dict = {c.id: c for c in all_active}
    active_dict[selected_cal.id] = selected_cal
    for t in (template_req.tasks or []):
        if t.calendar_uid and t.calendar_uid in calendars:
            active_dict[t.calendar_uid] = calendars[t.calendar_uid]

    assigned_res_ids = {a.resource_uid for a in (template_req.assignments or []) if a.resource_uid}
    dept_filter = {d.strip().lower() for d in (template_req.resource_departments or []) if d and d.strip()}
    if dept_filter:
        # Department filter applies to AD resources only; locally created resources (incl. resources added in
        # MS Project Desktop and imported back), project team members and task-assigned resources are always kept
        team_ids = set(template_req.selected_resource_ids or [])

        def _in_scope(r: ResourceModel) -> bool:
            if r.id in assigned_res_ids:
                return True
            if not r.is_active:
                return False
            if r.id in team_ids or not (r.ad_upn or "").strip():
                return True
            return (r.department or "").strip().lower() in dept_filter

        exported_resources = sorted([r for r in resources.values() if _in_scope(r)], key=lambda x: x.id)
    else:
        exported_resources = sorted(
            [r for r in resources.values() if r.is_active or r.id in assigned_res_ids],
            key=lambda x: x.id,
        )
    for res in exported_resources:
        if res.base_calendar_id in calendars:
            active_dict[res.base_calendar_id] = calendars[res.base_calendar_id]

    other_cals = sorted([c for cid, c in active_dict.items() if cid != selected_cal.id], key=lambda x: x.id)
    active_base_calendars = [selected_cal] + other_cals

    for cal_item in active_base_calendars:
        cal_el = ET.SubElement(calendars_el, "Calendar")
        ET.SubElement(cal_el, "UID").text = str(cal_item.id)
        ET.SubElement(cal_el, "Name").text = cal_item.name[:51]
        ET.SubElement(cal_el, "IsBaseCalendar").text = "1"
        ET.SubElement(cal_el, "IsBaselineCalendar").text = "0"
        # Base calendars do NOT have a parent BaseCalendarUID in MSPDI schema.

        # Write WeekDays with configured working hours (Mon-Sun)
        weekdays_el = ET.SubElement(cal_el, "WeekDays")
        weekday_map = {wd.day_type: wd for wd in cal_item.weekdays} if cal_item.weekdays else {}

        for day_type in range(1, 8):  # 1=Sunday, 2=Monday, ..., 7=Saturday
            wd_el = ET.SubElement(weekdays_el, "WeekDay")
            ET.SubElement(wd_el, "DayType").text = str(day_type)

            if day_type in weekday_map:
                wd_model = weekday_map[day_type]
                if wd_model.day_working and wd_model.working_times:
                    ET.SubElement(wd_el, "DayWorking").text = "1"
                    wtimes_el = ET.SubElement(wd_el, "WorkingTimes")
                    for shift in wd_model.working_times:
                        wt = ET.SubElement(wtimes_el, "WorkingTime")
                        ET.SubElement(wt, "FromTime").text = shift.from_time
                        ET.SubElement(wt, "ToTime").text = shift.to_time
                else:
                    ET.SubElement(wd_el, "DayWorking").text = "0"
            else:
                # Fallback to standard 40h working week (Mon-Fri 08-12, 13-17)
                if day_type in (1, 7):  # Weekend
                    ET.SubElement(wd_el, "DayWorking").text = "0"
                else:  # Working day
                    ET.SubElement(wd_el, "DayWorking").text = "1"
                    wtimes_el = ET.SubElement(wd_el, "WorkingTimes")
                    wt1 = ET.SubElement(wtimes_el, "WorkingTime")
                    ET.SubElement(wt1, "FromTime").text = "08:00:00"
                    ET.SubElement(wt1, "ToTime").text = "12:00:00"
                    wt2 = ET.SubElement(wtimes_el, "WorkingTime")
                    ET.SubElement(wt2, "FromTime").text = "13:00:00"
                    ET.SubElement(wt2, "ToTime").text = "17:00:00"

        # Write Exceptions nested inside <TimePeriod> (with <WorkingTimes> when DayWorking=1)
        if cal_item.exceptions:
            exceptions_el = ET.SubElement(cal_el, "Exceptions")
            sorted_exceptions = sorted(cal_item.exceptions, key=lambda x: x.from_date)
            for exc in sorted_exceptions:
                exc_el = ET.SubElement(exceptions_el, "Exception")
                ET.SubElement(exc_el, "EnteredByOccurrences").text = "0"

                tp_el = ET.SubElement(exc_el, "TimePeriod")
                ET.SubElement(tp_el, "FromDate").text = f"{exc.from_date.isoformat()}T00:00:00"
                ET.SubElement(tp_el, "ToDate").text = f"{exc.to_date.isoformat()}T23:59:59"

                ET.SubElement(exc_el, "Occurrences").text = "1"
                ET.SubElement(exc_el, "Name").text = exc.name
                ET.SubElement(exc_el, "Type").text = "1"
                ET.SubElement(exc_el, "DayWorking").text = "1" if exc.working else "0"

                if exc.working:
                    exc_wtimes_el = ET.SubElement(exc_el, "WorkingTimes")
                    exc_shifts = getattr(exc, "working_times", None) or [
                        {"from_time": "08:00:00", "to_time": "12:00:00"},
                        {"from_time": "13:00:00", "to_time": "17:00:00"},
                    ]
                    for s in exc_shifts:
                        f_time = s.from_time if hasattr(s, "from_time") else s["from_time"]
                        t_time = s.to_time if hasattr(s, "to_time") else s["to_time"]
                        wt_el = ET.SubElement(exc_wtimes_el, "WorkingTime")
                        ET.SubElement(wt_el, "FromTime").text = f_time
                        ET.SubElement(wt_el, "ToTime").text = t_time

    # Write Resource-Specific Derived Calendars (ALL Exported Resources)
    # In MS Project, a Resource's BaseCalendarUID controls task scheduling when assigned.
    # If the resource uses the default calendar (1) or an inactive calendar, inherit the Project's selected Base Calendar
    # so selecting a Project Base Calendar (e.g. Afternoon 28h) actually schedules assigned resources on that calendar.
    active_resources = exported_resources
    active_base_uids = {c.id for c in active_base_calendars}

    for res in active_resources:
        res_cal_el = ET.SubElement(calendars_el, "Calendar")
        res_cal_uid = 1000 + res.id
        ET.SubElement(res_cal_el, "UID").text = str(res_cal_uid)
        ET.SubElement(res_cal_el, "Name").text = res.name[:51]
        ET.SubElement(res_cal_el, "IsBaseCalendar").text = "0"
        ET.SubElement(res_cal_el, "IsBaselineCalendar").text = "0"
        if res.base_calendar_id in active_base_uids and res.base_calendar_id != 1:
            res_base_id = res.base_calendar_id
        else:
            res_base_id = selected_cal.id
        ET.SubElement(res_cal_el, "BaseCalendarUID").text = str(res_base_id)

    # 4. Tasks (Project Summary Task UID 0)
    tasks_el = ET.SubElement(root, "Tasks")
    summary_task = ET.SubElement(tasks_el, "Task")
    ET.SubElement(summary_task, "UID").text = "0"
    if template_req.project_guid:
        ET.SubElement(summary_task, "GUID").text = str(template_req.project_guid)
    ET.SubElement(summary_task, "ID").text = "0"
    ET.SubElement(summary_task, "Type").text = "1"
    ET.SubElement(summary_task, "IsNull").text = "0"
    ET.SubElement(summary_task, "CreateDate").text = now_iso
    ET.SubElement(summary_task, "Name").text = template_req.project_title
    ET.SubElement(summary_task, "WBS").text = "0"
    ET.SubElement(summary_task, "OutlineNumber").text = "0"
    ET.SubElement(summary_task, "OutlineLevel").text = "0"
    ET.SubElement(summary_task, "Priority").text = "500"
    ET.SubElement(summary_task, "Start").text = start_iso
    ET.SubElement(summary_task, "Finish").text = project_finish_iso if task_finishes or template_req.finish_date else f"{template_req.start_date.isoformat()}T{def_finish}"
    ET.SubElement(summary_task, "Duration").text = "PT0H0M0S"
    ET.SubElement(summary_task, "DurationFormat").text = "53"
    ET.SubElement(summary_task, "Work").text = "PT0H0M0S"
    ET.SubElement(summary_task, "Summary").text = "1"
    ET.SubElement(summary_task, "Critical").text = "1"

    # Custom field values on Project Summary Task (Project-level metadata)
    for field_name, field_val in template_req.project_custom_values.items():
        # Match with custom field definition
        matched_cf = next((cf for cf in template_req.custom_fields if cf.field_name == field_name or cf.alias == field_name), None)
        if matched_cf:
            f_id = matched_cf.field_id or get_field_id(matched_cf.entity, matched_cf.field_type, matched_cf.slot_number)[0]
            if str(f_id) in enterprise_field_ids or _is_enterprise_field(f_id):
                continue
            task_ext = ET.SubElement(summary_task, "ExtendedAttribute")
            ET.SubElement(task_ext, "FieldID").text = str(f_id)
            ET.SubElement(task_ext, "Value").text = str(field_val)

    if template_req.project_guid:
        tech_ext = ET.SubElement(summary_task, "ExtendedAttribute")
        ET.SubElement(tech_ext, "FieldID").text = "188744016"
        ET.SubElement(tech_ext, "Value").text = str(template_req.project_guid)

    # Export stored project tasks (UIDs 1..N) when present
    exported_task_uids = set()
    sorted_tasks = sorted(
        template_req.tasks or [],
        key=lambda t: (t.task_id if t.task_id is not None else t.task_uid, t.task_uid),
    )
    for seq_idx, t in enumerate(sorted_tasks, start=1):
        if t.task_uid <= 0 or t.task_uid in exported_task_uids:
            continue
        exported_task_uids.add(t.task_uid)
        t_el = ET.SubElement(tasks_el, "Task")
        t_id = t.task_id if (t.task_id is not None and t.task_id > 0) else seq_idx
        t_start_iso = _format_iso_dt(t.start_date, start_iso)
        t_finish_iso = _format_iso_dt(t.finish_date, t_start_iso)

        ET.SubElement(t_el, "UID").text = str(t.task_uid)
        ET.SubElement(t_el, "ID").text = str(t_id)
        ET.SubElement(t_el, "Name").text = t.name
        ET.SubElement(t_el, "Active").text = "1" if t.is_active else "0"
        ET.SubElement(t_el, "Manual").text = "1" if t.is_manual else "0"
        ET.SubElement(t_el, "Type").text = str(t.task_type if t.task_type in (0, 1, 2) else 0)
        ET.SubElement(t_el, "IsNull").text = "0"
        ET.SubElement(t_el, "CreateDate").text = now_iso
        if t.wbs:
            ET.SubElement(t_el, "WBS").text = t.wbs
        if t.outline_number:
            ET.SubElement(t_el, "OutlineNumber").text = t.outline_number
        ET.SubElement(t_el, "OutlineLevel").text = str(max(1, t.outline_level or 1))
        ET.SubElement(t_el, "Priority").text = str(t.priority if t.priority is not None else 500)
        ET.SubElement(t_el, "Start").text = t_start_iso
        ET.SubElement(t_el, "Finish").text = t_finish_iso
        ET.SubElement(t_el, "Duration").text = _format_iso_duration(t.duration_hours)
        ET.SubElement(t_el, "DurationFormat").text = "7"
        ET.SubElement(t_el, "Work").text = _format_iso_duration(t.work_hours)
        ET.SubElement(t_el, "Milestone").text = "1" if t.is_milestone else "0"
        ET.SubElement(t_el, "Summary").text = "1" if t.is_summary else "0"
        ET.SubElement(t_el, "PercentComplete").text = str(int(round(t.percent_complete or 0.0)))
        ET.SubElement(t_el, "PercentWorkComplete").text = str(int(round(t.percent_work_complete or 0.0)))
        ET.SubElement(t_el, "Cost").text = f"{(t.cost or 0.0):.2f}"
        ET.SubElement(t_el, "ActualCost").text = f"{(t.actual_cost or 0.0):.2f}"
        if t.actual_start:
            ET.SubElement(t_el, "ActualStart").text = t.actual_start.strftime("%Y-%m-%dT%H:%M:%S")
        if t.actual_finish:
            ET.SubElement(t_el, "ActualFinish").text = t.actual_finish.strftime("%Y-%m-%dT%H:%M:%S")
        if t.actual_work_hours:
            ET.SubElement(t_el, "ActualWork").text = _format_iso_duration(t.actual_work_hours)
        if t.remaining_work_hours:
            ET.SubElement(t_el, "RemainingWork").text = _format_iso_duration(t.remaining_work_hours)
        if t.fixed_cost:
            ET.SubElement(t_el, "FixedCost").text = f"{t.fixed_cost:.2f}"
        ET.SubElement(t_el, "ConstraintType").text = str(t.constraint_type or 0)
        if t.constraint_date:
            ET.SubElement(t_el, "ConstraintDate").text = t.constraint_date.strftime("%Y-%m-%dT%H:%M:%S")
        if t.deadline:
            ET.SubElement(t_el, "Deadline").text = t.deadline.strftime("%Y-%m-%dT%H:%M:%S")
        if t.calendar_uid and t.calendar_uid in active_base_uids:
            ET.SubElement(t_el, "CalendarUID").text = str(t.calendar_uid)
        if t.notes:
            ET.SubElement(t_el, "Notes").text = t.notes

        for pred in t.predecessors or []:
            pl_el = ET.SubElement(t_el, "PredecessorLink")
            ET.SubElement(pl_el, "PredecessorUID").text = str(pred.predecessor_uid)
            ET.SubElement(pl_el, "Type").text = str(pred.link_type if pred.link_type is not None else 1)
            ET.SubElement(pl_el, "CrossProject").text = "0"
            ET.SubElement(pl_el, "LinkLag").text = str(int(round((pred.lag_minutes or 0.0) * 10)))
            ET.SubElement(pl_el, "LagFormat").text = "7"

        for ea in t.extended_attributes or []:
            if str(ea.field_id) in enterprise_field_ids or _is_enterprise_field(ea.field_id):
                continue
            t_ext = ET.SubElement(t_el, "ExtendedAttribute")
            ET.SubElement(t_ext, "FieldID").text = str(ea.field_id)
            ET.SubElement(t_ext, "Value").text = str(ea.value)

        if t.baseline_cost or t.baseline_start or t.baseline_finish:
            b_el = ET.SubElement(t_el, "Baseline")
            ET.SubElement(b_el, "Number").text = "0"
            if t.baseline_start:
                ET.SubElement(b_el, "Start").text = t.baseline_start.strftime("%Y-%m-%dT%H:%M:%S")
            if t.baseline_finish:
                ET.SubElement(b_el, "Finish").text = t.baseline_finish.strftime("%Y-%m-%dT%H:%M:%S")
            if t.baseline_cost:
                ET.SubElement(b_el, "Cost").text = f"{t.baseline_cost:.2f}"

    # 5. Resources Section
    # IMPORTANT: In MS Project Desktop, <ID> is the 1-based row position on the Resource Sheet
    # (whereas <UID> is the stable unique identifier across schedules).
    # If <ID> has gaps or a huge jump (e.g. Project Budget with ID=9999 placed before other resources),
    # MS Project Desktop's Resource Sheet table breaks or hides rows after the non-sequential ID.
    resources_el = ET.SubElement(root, "Resources")

    # Standard Null Resource (UID 0, ID 0)
    null_res = ET.SubElement(resources_el, "Resource")
    ET.SubElement(null_res, "UID").text = "0"
    ET.SubElement(null_res, "ID").text = "0"
    ET.SubElement(null_res, "Type").text = "1"
    ET.SubElement(null_res, "IsNull").text = "0"

    # Enterprise Resources: ALL Active Resources exported to Project desktop with contiguous 1..N row IDs
    next_row_id = 1
    for res in active_resources:
        res_el = ET.SubElement(resources_el, "Resource")
        # Stable UID across files; contiguous 1-based row ID for MS Project Resource Sheet
        ET.SubElement(res_el, "UID").text = str(res.id)
        ET.SubElement(res_el, "ID").text = str(next_row_id)
        next_row_id += 1
        ET.SubElement(res_el, "GUID").text = res.guid
        ET.SubElement(res_el, "Name").text = res.name
        
        # Resource Type: 0=Material, 1=Work, 2=Cost
        res_type_num = RESOURCE_TYPE_MAP.get(res.resource_type, 1)
        # MS Project expects Cost resources as Type=0 + IsCostResource=1 (Type=2 is opened as Work)
        ET.SubElement(res_el, "Type").text = "0" if res_type_num == 2 else str(res_type_num)
        ET.SubElement(res_el, "IsNull").text = "0"
        if res_type_num == 2:
            ET.SubElement(res_el, "IsCostResource").text = "1"

        if res.email:
            ET.SubElement(res_el, "EmailAddress").text = res.email
        if res.department:
            ET.SubElement(res_el, "Group").text = res.department

        # Standard Work resource defaults expected by MS Project Resource Sheet
        if res_type_num == 1:
            ET.SubElement(res_el, "MaxUnits").text = "1.00"
            ET.SubElement(res_el, "PeakUnits").text = "1.00"
            ET.SubElement(res_el, "OverAllocated").text = "0"

        # Top-level default rate summary (Table A) for Resource Sheet columns
        table_a_rates = [r for r in (res.rates or []) if RATE_TABLE_MAP.get(r.rate_table, 0) == 0]
        default_rate = sorted(table_a_rates, key=lambda r: r.effective_date or date.min)[-1] if table_a_rates else (res.rates[0] if res.rates else None)
        if default_rate and res_type_num == 1:
            ET.SubElement(res_el, "StandardRate").text = f"{default_rate.standard_rate:.2f}"
            ET.SubElement(res_el, "StandardRateFormat").text = "2"
            ET.SubElement(res_el, "OvertimeRate").text = f"{default_rate.overtime_rate:.2f}"
            ET.SubElement(res_el, "OvertimeRateFormat").text = "2"
            ET.SubElement(res_el, "CostPerUse").text = f"{default_rate.cost_per_use:.2f}"

        ET.SubElement(res_el, "AccrueAt").text = "3"  # Prorated

        # Calendar UID (Resource derived calendar)
        res_cal_uid = 1000 + res.id
        ET.SubElement(res_el, "CalendarUID").text = str(res_cal_uid)

        # Generic Flag (IsGeneric)
        ET.SubElement(res_el, "IsGeneric").text = "1" if res.is_generic else "0"
        ET.SubElement(res_el, "IsInactive").text = "0" if res.is_active else "1"
        ET.SubElement(res_el, "IsEnterprise").text = "0"
        ET.SubElement(res_el, "BookingType").text = "1"

        # Extended Attributes on Resource (e.g. Cost Center)
        for field_name, field_val in res.custom_field_values.items():
            matched_cf = next((cf for cf in template_req.custom_fields if cf.field_name == field_name or cf.alias == field_name), None)
            if matched_cf:
                f_id = matched_cf.field_id or get_field_id(matched_cf.entity, matched_cf.field_type, matched_cf.slot_number)[0]
                if str(f_id) in enterprise_field_ids or _is_enterprise_field(f_id):
                    continue
                res_ext = ET.SubElement(res_el, "ExtendedAttribute")
                ET.SubElement(res_ext, "FieldID").text = str(f_id)
                ET.SubElement(res_ext, "Value").text = str(field_val)

        # Cost Rate Tables A-E (Rates strictly sorted chronologically)
        if res.rates:
            rates_el = ET.SubElement(res_el, "Rates")
            for rate, rate_table_idx, rates_from_iso, rates_to_iso in _build_rate_periods(res.rates):
                rate_entry = ET.SubElement(rates_el, "Rate")
                ET.SubElement(rate_entry, "RatesFrom").text = rates_from_iso
                ET.SubElement(rate_entry, "RatesTo").text = rates_to_iso
                ET.SubElement(rate_entry, "RateTable").text = str(rate_table_idx)
                ET.SubElement(rate_entry, "StandardRate").text = f"{rate.standard_rate:.2f}"
                ET.SubElement(rate_entry, "StandardRateFormat").text = "2"  # Per hour
                ET.SubElement(rate_entry, "OvertimeRate").text = f"{rate.overtime_rate:.2f}"
                ET.SubElement(rate_entry, "OvertimeRateFormat").text = "2"
                ET.SubElement(rate_entry, "CostPerUse").text = f"{rate.cost_per_use:.2f}"

    # Budget Resource if budget is specified (placed after enterprise resources with sequential row ID)
    budget_resource_uid = 9999
    has_budget = template_req.budget_cost is not None and template_req.budget_cost > 0
    if has_budget:
        b_res = ET.SubElement(resources_el, "Resource")
        ET.SubElement(b_res, "UID").text = str(budget_resource_uid)
        ET.SubElement(b_res, "ID").text = str(next_row_id)
        ET.SubElement(b_res, "Name").text = "Project Budget"
        # Cost resource: MS Project reads Type=0 + IsCostResource=1 (Type=2 is opened as a Work resource)
        ET.SubElement(b_res, "Type").text = "0"
        ET.SubElement(b_res, "IsNull").text = "0"
        ET.SubElement(b_res, "AccrueAt").text = "3"
        ET.SubElement(b_res, "IsCostResource").text = "1"
        ET.SubElement(b_res, "IsBudget").text = "1"
        ET.SubElement(b_res, "IsGeneric").text = "0"
        ET.SubElement(b_res, "IsInactive").text = "0"
        next_row_id += 1

    # Work-type Budget Resource (Task 0 Budget Work, hours) when the project carries budget work
    budget_work_resource_uid = 9998
    has_budget_work = template_req.budget_work_hours is not None and template_req.budget_work_hours > 0
    if has_budget_work:
        bw_res = ET.SubElement(resources_el, "Resource")
        ET.SubElement(bw_res, "UID").text = str(budget_work_resource_uid)
        ET.SubElement(bw_res, "ID").text = str(next_row_id)
        ET.SubElement(bw_res, "Name").text = "Project Budget Work"
        ET.SubElement(bw_res, "Type").text = "1"  # Work resource
        ET.SubElement(bw_res, "IsNull").text = "0"
        ET.SubElement(bw_res, "MaxUnits").text = "1.00"
        ET.SubElement(bw_res, "AccrueAt").text = "3"
        ET.SubElement(bw_res, "IsBudget").text = "1"
        ET.SubElement(bw_res, "IsGeneric").text = "0"
        ET.SubElement(bw_res, "IsInactive").text = "0"

    # 6. Assignments Section (Budget assignments to Task 0 + Task-to-Resource assignments)
    assignments_el = ET.SubElement(root, "Assignments")
    used_assignment_uids = set()
    if has_budget:
        budget_assignment = ET.SubElement(assignments_el, "Assignment")
        ET.SubElement(budget_assignment, "UID").text = "1"
        used_assignment_uids.add(1)
        ET.SubElement(budget_assignment, "TaskUID").text = "0"
        ET.SubElement(budget_assignment, "ResourceUID").text = str(budget_resource_uid)
        ET.SubElement(budget_assignment, "Units").text = "0"
        ET.SubElement(budget_assignment, "Work").text = "PT0H0M0S"
        ET.SubElement(budget_assignment, "ActualWork").text = "PT0H0M0S"
        ET.SubElement(budget_assignment, "RemainingWork").text = "PT0H0M0S"
        ET.SubElement(budget_assignment, "BudgetCost").text = f"{template_req.budget_cost:.2f}"
    if has_budget_work:
        total_minutes = int(round(template_req.budget_work_hours * 60))
        work_assignment = ET.SubElement(assignments_el, "Assignment")
        ET.SubElement(work_assignment, "UID").text = "2"
        used_assignment_uids.add(2)
        ET.SubElement(work_assignment, "TaskUID").text = "0"
        ET.SubElement(work_assignment, "ResourceUID").text = str(budget_work_resource_uid)
        ET.SubElement(work_assignment, "Units").text = "0"
        ET.SubElement(work_assignment, "Work").text = "PT0H0M0S"
        ET.SubElement(work_assignment, "ActualWork").text = "PT0H0M0S"
        ET.SubElement(work_assignment, "RemainingWork").text = "PT0H0M0S"
        ET.SubElement(work_assignment, "BudgetWork").text = f"PT{total_minutes // 60}H{total_minutes % 60}M0S"

    exported_res_uids = {r.id for r in active_resources}
    next_asgn_uid = max(used_assignment_uids, default=0) + 1
    for a in (template_req.assignments or []):
        if a.task_uid not in exported_task_uids or a.resource_uid not in exported_res_uids:
            continue
        a_uid = a.assignment_uid if (a.assignment_uid and a.assignment_uid not in used_assignment_uids) else next_asgn_uid
        used_assignment_uids.add(a_uid)
        next_asgn_uid = max(next_asgn_uid + 1, a_uid + 1)

        a_el = ET.SubElement(assignments_el, "Assignment")
        ET.SubElement(a_el, "UID").text = str(a_uid)
        ET.SubElement(a_el, "TaskUID").text = str(a.task_uid)
        ET.SubElement(a_el, "ResourceUID").text = str(a.resource_uid)
        ET.SubElement(a_el, "PercentWorkComplete").text = str(int(round(a.percent_work_complete or 0.0)))
        ET.SubElement(a_el, "Units").text = f"{(a.units if a.units is not None else 1.0):.2f}"
        ET.SubElement(a_el, "Work").text = _format_iso_duration(a.work_hours)
        ET.SubElement(a_el, "ActualWork").text = _format_iso_duration(a.actual_work_hours)
        ET.SubElement(a_el, "RemainingWork").text = _format_iso_duration(a.remaining_work_hours)
        if a.start_date:
            ET.SubElement(a_el, "Start").text = a.start_date.strftime("%Y-%m-%dT%H:%M:%S")
        if a.finish_date:
            ET.SubElement(a_el, "Finish").text = a.finish_date.strftime("%Y-%m-%dT%H:%M:%S")
        ET.SubElement(a_el, "CostRateTable").text = str(a.cost_rate_table if 0 <= (a.cost_rate_table or 0) <= 4 else 0)
        ET.SubElement(a_el, "Cost").text = f"{(a.cost or 0.0):.2f}"
        ET.SubElement(a_el, "ActualCost").text = f"{(a.actual_cost or 0.0):.2f}"
        if a.baseline_cost:
            ab_el = ET.SubElement(a_el, "Baseline")
            ET.SubElement(ab_el, "Number").text = "0"
            ET.SubElement(ab_el, "Cost").text = f"{a.baseline_cost:.2f}"

    _apply_mspdi_element_order(root)

    # Prettify and serialize XML output with explicit UTF-8 declaration
    rough_string = ET.tostring(root, encoding="utf-8")
    reparsed = minidom.parseString(rough_string)
    return reparsed.toprettyxml(indent="  ", encoding="UTF-8").decode("utf-8")
