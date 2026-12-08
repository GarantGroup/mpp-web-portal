"""
Extraction of reusable master data (resources with cost rate tables A-E, calendars, custom field
definitions, tasks with predecessor links, and budget work) from a Microsoft Project MSPDI document.

Works namespace-agnostically on an ElementTree root. Costs in files saved by Microsoft Project are
stored in hundredths of the currency unit; the caller supplies `cost_scale` (0.01 for such files, 1.0
for portal/test generated files that store plain currency).
"""

import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional
import xml.etree.ElementTree as ET

RATE_TABLE_LETTERS = "ABCDE"
RESOURCE_TYPE_NAMES = {0: "Material", 1: "Work", 2: "Cost"}
# High byte of an MSPDI FieldID identifies the owning entity of a custom field
_FIELD_ENTITY_BY_HIGH_BYTE = {0x0B: "Task", 0x0C: "Resource", 0x0D: "Project"}
_FIELD_TYPE_PREFIXES = (
    ("Text", "Text"),
    ("Number", "Number"),
    ("Cost", "Cost"),
    ("Date", "Date"),
    ("Start", "Date"),
    ("Finish", "Date"),
    ("Flag", "Flag"),
)
# Rate table start used by Microsoft Project for "from the beginning of time"
_RATE_EPOCH = date(1984, 1, 1)


def _ln(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child(el: Optional[ET.Element], name: str) -> Optional[ET.Element]:
    if el is None:
        return None
    for c in el:
        if _ln(c.tag) == name:
            return c
    return None


def _children(el: Optional[ET.Element], name: str) -> List[ET.Element]:
    if el is None:
        return []
    return [c for c in el if _ln(c.tag) == name]


def _text(el: Optional[ET.Element], name: str) -> Optional[str]:
    c = _child(el, name)
    if c is not None and c.text and c.text.strip():
        return c.text.strip()
    return None


def _float(val: Optional[str], default: float = 0.0) -> float:
    try:
        return float(val) if val is not None else default
    except (TypeError, ValueError):
        return default


def _int(val: Optional[str], default: Optional[int] = None) -> Optional[int]:
    try:
        return int(float(val)) if val is not None else default
    except (TypeError, ValueError):
        return default


def _hours(val: Optional[str]) -> float:
    """Converts an ISO-8601 MSPDI duration such as PT12H30M0S to hours."""
    if not val:
        return 0.0
    m = re.match(r"^PT(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?$", val.strip())
    if not m:
        return 0.0
    return float(m.group(1) or 0.0) + float(m.group(2) or 0.0) / 60.0 + float(m.group(3) or 0.0) / 3600.0


def _datetime(val: Optional[str]) -> Optional[datetime]:
    if not val:
        return None
    try:
        return datetime.fromisoformat(val.strip())
    except ValueError:
        return None


def _date(val: Optional[str]) -> Optional[date]:
    dt = _datetime(val)
    return dt.date() if dt else None


def _baseline_value(el: ET.Element, direct_tag: str, nested_tag: str, scale: float = 1.0) -> float:
    """Reads a baseline value (baseline 0 / un-numbered) from a direct tag or a nested <Baseline>."""
    direct = _float(_text(el, direct_tag))
    if direct:
        return direct * scale
    for b in _children(el, "Baseline"):
        number = _text(b, "Number")
        if number not in (None, "0"):
            continue
        val = _float(_text(b, nested_tag))
        if val:
            return val * scale
    return 0.0


def _baseline_datetime(el: ET.Element, direct_tag: str, nested_tag: str) -> Optional[datetime]:
    """Reads a baseline datetime (baseline 0 / un-numbered) from a direct tag or a nested <Baseline>."""
    direct = _datetime(_text(el, direct_tag))
    if direct:
        return direct
    for b in _children(el, "Baseline"):
        number = _text(b, "Number")
        if number not in (None, "0"):
            continue
        val = _datetime(_text(b, nested_tag))
        if val:
            return val
    return None


def _extract_extended_attr_values(el: ET.Element) -> List[Dict[str, str]]:
    """Extracts <ExtendedAttribute><FieldID>...</FieldID><Value>...</Value></ExtendedAttribute> entries."""
    attrs: List[Dict[str, str]] = []
    for ea in _children(el, "ExtendedAttribute"):
        fid = _text(ea, "FieldID")
        val = _text(ea, "Value")
        if fid and val is not None:
            attrs.append({"field_id": fid, "value": val})
    return attrs


def _extract_resources(root: ET.Element, cost_scale: float) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for r in _children(_child(root, "Resources"), "Resource"):
        uid = _int(_text(r, "UID"))
        name = _text(r, "Name")
        if uid is None or uid == 0 or not name:
            continue
        type_code = _int(_text(r, "Type"), 1)
        if _text(r, "IsCostResource") == "1":
            # MS Project / MPXJ mark Cost resources as Type=0 + IsCostResource=1
            type_code = 2
        is_budget = _text(r, "IsBudget") == "1" or "budget" in name.lower()
        rates: List[Dict[str, Any]] = []
        for rate in _children(_child(r, "Rates"), "Rate"):
            idx = _int(_text(rate, "RateTable"), 0)
            if idx is None or not 0 <= idx < len(RATE_TABLE_LETTERS):
                continue
            rates.append({
                "rate_table": RATE_TABLE_LETTERS[idx],
                "rates_from": _date(_text(rate, "RatesFrom")),
                "rates_to": _date(_text(rate, "RatesTo")),
                "standard_rate": _float(_text(rate, "StandardRate")),
                "overtime_rate": _float(_text(rate, "OvertimeRate")),
                "cost_per_use": _float(_text(rate, "CostPerUse")),
            })
        out.append({
            "uid": uid,
            "name": name,
            "resource_type": RESOURCE_TYPE_NAMES.get(type_code, "Work"),
            "is_generic": _text(r, "IsGeneric") == "1",
            "is_budget": is_budget,
            "is_inactive": _text(r, "IsInactive") == "1",
            "email": _text(r, "EmailAddress"),
            "group": _text(r, "Group"),
            "initials": _text(r, "Initials"),
            "calendar_uid": _int(_text(r, "CalendarUID")),
            "rates": rates,
            "extended_attributes": _extract_extended_attr_values(r),
        })
    return out


def _shifts(el: Optional[ET.Element]) -> List[Dict[str, str]]:
    return [
        {"from_time": _text(wt, "FromTime"), "to_time": _text(wt, "ToTime")}
        for wt in _children(_child(el, "WorkingTimes"), "WorkingTime")
        if _text(wt, "FromTime") and _text(wt, "ToTime")
    ]


def _extract_calendars(root: ET.Element) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for c in _children(_child(root, "Calendars"), "Calendar"):
        uid = _int(_text(c, "UID"))
        name = _text(c, "Name")
        if uid is None or not name:
            continue
        weekdays = []
        for wd in _children(_child(c, "WeekDays"), "WeekDay"):
            day_type = _int(_text(wd, "DayType"))
            if day_type is None or not 1 <= day_type <= 7:
                continue
            weekdays.append({
                "day_type": day_type,
                "working": _text(wd, "DayWorking") == "1",
                "shifts": _shifts(wd),
            })
        exceptions = []
        for ex in _children(_child(c, "Exceptions"), "Exception"):
            period = _child(ex, "TimePeriod")
            f_date = _date(_text(period, "FromDate"))
            t_date = _date(_text(period, "ToDate"))
            if not f_date or not t_date:
                continue
            exceptions.append({
                "name": _text(ex, "Name") or "Exception",
                "from_date": f_date,
                "to_date": t_date,
                "working": _text(ex, "DayWorking") == "1",
                "shifts": _shifts(ex),
            })
        out.append({
            "uid": uid,
            "name": name,
            "is_base": _text(c, "IsBaseCalendar") == "1",
            "base_uid": _int(_text(c, "BaseCalendarUID")),
            "weekdays": weekdays,
            "exceptions": exceptions,
        })
    return out


def _extract_custom_fields(root: ET.Element) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for ea in _children(_child(root, "ExtendedAttributes"), "ExtendedAttribute"):
        field_id = _int(_text(ea, "FieldID"))
        field_name = _text(ea, "FieldName")
        if field_id is None or not field_name:
            continue
        entity = _FIELD_ENTITY_BY_HIGH_BYTE.get((field_id >> 24) & 0xFF)
        if not entity:
            continue
        field_type = "Text"
        slot = 1
        m = re.match(r"^([A-Za-z]+?)(\d+)$", field_name.replace(" ", ""))
        if m:
            slot = int(m.group(2))
            for prefix, mapped in _FIELD_TYPE_PREFIXES:
                if m.group(1).lower() == prefix.lower():
                    field_type = mapped
                    break
        out.append({
            "field_id": str(field_id),
            "field_name": field_name,
            "alias": _text(ea, "Alias"),
            "entity": entity,
            "field_type": field_type,
            "slot_number": slot,
        })
    return out


def _extract_tasks(root: ET.Element, cost_scale: float) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for t in _children(_child(root, "Tasks"), "Task"):
        uid = _int(_text(t, "UID"))
        if uid is None or uid == 0 or _text(t, "IsNull") == "1":
            continue
        name = _text(t, "Name")
        if not name:
            continue
        preds = []
        for link in _children(t, "PredecessorLink"):
            p_uid = _int(_text(link, "PredecessorUID"))
            if p_uid is None:
                continue
            preds.append({
                "predecessor_uid": p_uid,
                "link_type": _int(_text(link, "Type"), 1),
                # MSPDI LinkLag is expressed in tenths of a minute
                "lag_minutes": _float(_text(link, "LinkLag")) / 10.0,
            })
        cal_uid = _int(_text(t, "CalendarUID"))
        if cal_uid is not None and cal_uid <= 0:
            cal_uid = None
        out.append({
            "uid": uid,
            "id": _int(_text(t, "ID")),
            "name": name,
            "wbs": _text(t, "WBS"),
            "outline_number": _text(t, "OutlineNumber"),
            "outline_level": _int(_text(t, "OutlineLevel"), 1),
            "task_type": _int(_text(t, "Type"), 0),
            "is_summary": _text(t, "Summary") == "1",
            "is_milestone": _text(t, "Milestone") == "1",
            "is_manual": _text(t, "Manual") == "1",
            "is_active": _text(t, "Active") != "0",
            "start": _datetime(_text(t, "Start")),
            "finish": _datetime(_text(t, "Finish")),
            "actual_start": _datetime(_text(t, "ActualStart")),
            "actual_finish": _datetime(_text(t, "ActualFinish")),
            "baseline_start": _baseline_datetime(t, "BaselineStart", "Start"),
            "baseline_finish": _baseline_datetime(t, "BaselineFinish", "Finish"),
            "duration_hours": _hours(_text(t, "Duration")),
            "work_hours": _hours(_text(t, "Work")),
            "actual_work_hours": _hours(_text(t, "ActualWork")),
            "remaining_work_hours": _hours(_text(t, "RemainingWork")),
            "percent_complete": _float(_text(t, "PercentComplete")),
            "percent_work_complete": _float(_text(t, "PercentWorkComplete")),
            "cost": round(_float(_text(t, "Cost")) * cost_scale, 2),
            "actual_cost": round(_float(_text(t, "ActualCost")) * cost_scale, 2),
            "baseline_cost": round(_baseline_value(t, "BaselineCost", "Cost", cost_scale), 2),
            "fixed_cost": round(_float(_text(t, "FixedCost")) * cost_scale, 2),
            "constraint_type": _int(_text(t, "ConstraintType"), 0),
            "constraint_date": _datetime(_text(t, "ConstraintDate")),
            "deadline": _datetime(_text(t, "Deadline")),
            "priority": _int(_text(t, "Priority")),
            "calendar_uid": cal_uid,
            "notes": _text(t, "Notes"),
            "predecessors": preds,
            "extended_attributes": _extract_extended_attr_values(t),
        })
    return out


def _extract_assignments(root: ET.Element, cost_scale: float) -> List[Dict[str, Any]]:
    """Extracts task-to-resource assignments (excluding Task 0 budget assignments and unassigned placeholders)."""
    out: List[Dict[str, Any]] = []
    next_uid = 1
    for a in _children(_child(root, "Assignments"), "Assignment"):
        task_uid = _int(_text(a, "TaskUID"))
        resource_uid = _int(_text(a, "ResourceUID"))
        if task_uid is None or task_uid <= 0 or resource_uid is None or resource_uid <= 0:
            continue
        uid = _int(_text(a, "UID"))
        if uid is None:
            uid = next_uid
        next_uid = max(next_uid + 1, uid + 1)
        out.append({
            "uid": uid,
            "task_uid": task_uid,
            "resource_uid": resource_uid,
            "units": _float(_text(a, "Units"), 1.0),
            "work_hours": _hours(_text(a, "Work")),
            "actual_work_hours": _hours(_text(a, "ActualWork")),
            "remaining_work_hours": _hours(_text(a, "RemainingWork")),
            "cost": round(_float(_text(a, "Cost")) * cost_scale, 2),
            "actual_cost": round(_float(_text(a, "ActualCost")) * cost_scale, 2),
            "baseline_cost": round(_baseline_value(a, "BaselineCost", "Cost", cost_scale), 2),
            "start": _datetime(_text(a, "Start")),
            "finish": _datetime(_text(a, "Finish")),
            "cost_rate_table": _int(_text(a, "CostRateTable"), 0) or 0,
            "percent_work_complete": _float(_text(a, "PercentWorkComplete")),
        })
    return out


def _extract_budget_work_hours(root: ET.Element) -> float:
    """Sums <BudgetWork> of Task 0 (project summary) assignments, in hours."""
    total = 0.0
    for a in _children(_child(root, "Assignments"), "Assignment"):
        if _text(a, "TaskUID") in ("0", None):
            total += _hours(_text(a, "BudgetWork"))
    return round(total, 2)


def extract_master_data(root: ET.Element, cost_scale: float = 1.0) -> Dict[str, Any]:
    """Returns resources (with rate tables), calendars, custom fields, tasks, assignments and budget work hours."""
    return {
        "resources_detail": _extract_resources(root, cost_scale),
        "calendars": _extract_calendars(root),
        "custom_fields": _extract_custom_fields(root),
        "tasks": _extract_tasks(root, cost_scale),
        "assignments": _extract_assignments(root, cost_scale),
        "budget_work_hours": _extract_budget_work_hours(root),
        "minutes_per_day": _int(_text(root, "MinutesPerDay")),
        "minutes_per_week": _int(_text(root, "MinutesPerWeek")),
        "days_per_month": _int(_text(root, "DaysPerMonth")),
        "currency_code": _text(root, "CurrencyCode"),
        "project_calendar_uid": _int(_text(root, "CalendarUID")),
    }
