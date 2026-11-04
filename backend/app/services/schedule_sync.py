"""
Persistence of schedule-derived data: project tasks (with predecessor links) and portal master data
(resources, cost rate tables A-E, base calendars, custom field definitions) imported from an MPP/MSPDI file.
"""

from datetime import date
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from backend.app.db.models import (
    AuditLogDB,
    CalendarDB,
    CalendarExceptionDB,
    CalendarWeekdayDB,
    CalendarWorkingShiftDB,
    CustomFieldDB,
    ProjectTaskDB,
    ProjectTaskLinkDB,
    RatePeriodDB,
    ResourceDB,
)
from backend.app.models.enums import (
    CustomFieldEntityEnum,
    CustomFieldTypeEnum,
    RateTableEnum,
    ResourceTypeEnum,
)

# Microsoft Project uses 1984-01-01 as "from the beginning" and 2149-12-31 as "open ended"
_RATE_EPOCH = date(1984, 1, 1)
_RATE_OPEN_END_YEAR = 2049
_BASELINE_98_CALENDAR_MARKER = "microsoft project 98 baseline calendar"


def replace_project_tasks(db: Session, project_id: int, tasks: Optional[List[Dict[str, Any]]]) -> int:
    """
    Replaces the stored task list of a project with the tasks parsed from the latest schedule.
    A schedule without tasks (only the project summary Task 0) leaves existing tasks untouched.
    Returns the number of stored tasks.
    """
    if not tasks:
        return 0

    old_task_ids = [row[0] for row in db.query(ProjectTaskDB.id).filter(ProjectTaskDB.project_id == project_id).all()]
    if old_task_ids:
        # Bulk deletes bypass ORM cascade and SQLite may not enforce FKs: remove links explicitly first
        db.query(ProjectTaskLinkDB).filter(ProjectTaskLinkDB.task_id.in_(old_task_ids)).delete(synchronize_session=False)
        db.query(ProjectTaskDB).filter(ProjectTaskDB.id.in_(old_task_ids)).delete(synchronize_session=False)

    seen_uids = set()
    for t in tasks:
        if t["uid"] in seen_uids:
            continue
        seen_uids.add(t["uid"])
        row = ProjectTaskDB(
            project_id=project_id,
            task_uid=t["uid"],
            task_id=t.get("id"),
            name=(t.get("name") or "")[:500],
            wbs=t.get("wbs"),
            outline_number=t.get("outline_number"),
            outline_level=t.get("outline_level") or 1,
            is_summary=bool(t.get("is_summary")),
            is_milestone=bool(t.get("is_milestone")),
            is_manual=bool(t.get("is_manual")),
            is_active=bool(t.get("is_active", True)),
            start_date=t.get("start"),
            finish_date=t.get("finish"),
            duration_hours=t.get("duration_hours") or 0.0,
            work_hours=t.get("work_hours") or 0.0,
            percent_complete=t.get("percent_complete") or 0.0,
            percent_work_complete=t.get("percent_work_complete") or 0.0,
            cost=t.get("cost") or 0.0,
            actual_cost=t.get("actual_cost") or 0.0,
            baseline_cost=t.get("baseline_cost") or 0.0,
            constraint_type=t.get("constraint_type") or 0,
            constraint_date=t.get("constraint_date"),
            priority=t.get("priority"),
        )
        for link in t.get("predecessors") or []:
            row.links.append(
                ProjectTaskLinkDB(
                    predecessor_uid=link["predecessor_uid"],
                    link_type=link.get("link_type") if link.get("link_type") is not None else 1,
                    lag_minutes=link.get("lag_minutes") or 0.0,
                )
            )
        db.add(row)
    return len(seen_uids)


def _rate_dates(rate: Dict[str, Any]):
    eff = rate.get("rates_from")
    if eff is not None and eff <= _RATE_EPOCH:
        eff = None
    to = rate.get("rates_to")
    if to is not None and to.year >= _RATE_OPEN_END_YEAR:
        to = None
    return eff, to


def _import_calendars(db: Session, parsed: Dict[str, Any], summary: Dict[str, int]) -> Dict[int, int]:
    """Creates missing base calendars by name. Returns mapping of file calendar UID -> portal calendar id."""
    uid_to_id: Dict[int, int] = {}
    for cal in parsed.get("calendars") or []:
        if not cal["is_base"] or _BASELINE_98_CALENDAR_MARKER in cal["name"].lower():
            continue
        existing = db.query(CalendarDB).filter(CalendarDB.name.ilike(cal["name"][:255])).first()
        if existing:
            uid_to_id[cal["uid"]] = existing.id
            summary["calendars_skipped"] += 1
            continue

        new_cal = CalendarDB(name=cal["name"][:255], is_base_calendar=True, base_calendar_uid=-1)
        if cal["uid"] == parsed.get("project_calendar_uid") and parsed.get("minutes_per_day"):
            new_cal.hours_per_day = parsed["minutes_per_day"] / 60.0
            if parsed.get("minutes_per_week"):
                new_cal.hours_per_week = parsed["minutes_per_week"] / 60.0
            if parsed.get("days_per_month"):
                new_cal.days_per_month = parsed["days_per_month"]
        db.add(new_cal)
        db.flush()

        for wd in cal["weekdays"]:
            wd_row = CalendarWeekdayDB(calendar_id=new_cal.id, day_type=wd["day_type"], day_working=wd["working"])
            db.add(wd_row)
            db.flush()
            if wd["working"]:
                for shift in wd["shifts"]:
                    db.add(CalendarWorkingShiftDB(weekday_id=wd_row.id, from_time=shift["from_time"], to_time=shift["to_time"]))

        for ex in cal["exceptions"]:
            shifts = ex["shifts"] if ex["working"] else []
            exc = CalendarExceptionDB(
                calendar_id=new_cal.id,
                name=ex["name"][:255],
                from_date=ex["from_date"],
                to_date=ex["to_date"],
                working=ex["working"],
                shift1_from=shifts[0]["from_time"] if len(shifts) > 0 else None,
                shift1_to=shifts[0]["to_time"] if len(shifts) > 0 else None,
                shift2_from=shifts[1]["from_time"] if len(shifts) > 1 else None,
                shift2_to=shifts[1]["to_time"] if len(shifts) > 1 else None,
                source="IMPORT",
            )
            db.add(exc)

        uid_to_id[cal["uid"]] = new_cal.id
        summary["calendars_created"] += 1
    return uid_to_id


def _import_custom_fields(db: Session, parsed: Dict[str, Any], summary: Dict[str, int]) -> None:
    for cf in parsed.get("custom_fields") or []:
        if db.query(CustomFieldDB).filter(CustomFieldDB.field_id == cf["field_id"]).first():
            summary["custom_fields_skipped"] += 1
            continue
        db.add(
            CustomFieldDB(
                field_name=cf["field_name"][:255],
                entity=CustomFieldEntityEnum(cf["entity"]),
                field_type=CustomFieldTypeEnum(cf["field_type"]),
                slot_number=cf["slot_number"],
                field_id=cf["field_id"],
                alias=(cf.get("alias") or None),
            )
        )
        summary["custom_fields_created"] += 1


def import_master_data(db: Session, parsed: Dict[str, Any], created_by: str, dry_run: bool = True) -> Dict[str, Any]:
    """
    Upserts calendars, custom field definitions, resources and their cost rate tables from a parsed schedule.
    Existing records (matched by name / email / field id / table+effective date) are never overwritten.
    With dry_run=True all changes are rolled back and only the summary is returned.
    """
    summary: Dict[str, int] = {
        "calendars_created": 0,
        "calendars_skipped": 0,
        "custom_fields_created": 0,
        "custom_fields_skipped": 0,
        "resources_created": 0,
        "resources_matched": 0,
        "resources_skipped": 0,
        "rates_created": 0,
        "rates_skipped": 0,
    }
    calendar_by_uid_file = {c["uid"]: c for c in (parsed.get("calendars") or [])}

    try:
        uid_to_cal_id = _import_calendars(db, parsed, summary)
        _import_custom_fields(db, parsed, summary)

        for res in parsed.get("resources_detail") or []:
            name = (res.get("name") or "").strip()
            if res.get("is_budget") or not name or name.startswith("<"):
                summary["resources_skipped"] += 1
                continue

            match = None
            if res.get("email"):
                match = db.query(ResourceDB).filter(ResourceDB.email.ilike(res["email"])).first()
            if not match:
                match = db.query(ResourceDB).filter(ResourceDB.name.ilike(name)).first()

            if match:
                summary["resources_matched"] += 1
                resource = match
            else:
                # Resource calendars are derived from a base calendar: link the base calendar by its portal id
                file_cal = calendar_by_uid_file.get(res.get("calendar_uid"))
                base_uid = file_cal["base_uid"] if file_cal and not file_cal["is_base"] else (file_cal["uid"] if file_cal else None)
                base_cal_id = uid_to_cal_id.get(base_uid, 1) if base_uid is not None else 1
                if not db.query(CalendarDB).filter(CalendarDB.id == base_cal_id).first():
                    first_cal = db.query(CalendarDB).first()
                    base_cal_id = first_cal.id if first_cal else 1

                resource = ResourceDB(
                    name=name[:255],
                    email=res.get("email"),
                    department=res.get("group"),
                    resource_type=ResourceTypeEnum(res["resource_type"]),
                    is_generic=bool(res.get("is_generic")),
                    is_active=not res.get("is_inactive"),
                    base_calendar_id=base_cal_id,
                )
                db.add(resource)
                db.flush()
                summary["resources_created"] += 1

            for rate in res.get("rates") or []:
                if not (rate["standard_rate"] or rate["overtime_rate"] or rate["cost_per_use"]):
                    continue
                eff, rates_to = _rate_dates(rate)
                table = RateTableEnum(rate["rate_table"])
                duplicate = (
                    db.query(RatePeriodDB)
                    .filter(
                        RatePeriodDB.resource_id == resource.id,
                        RatePeriodDB.rate_table == table,
                        RatePeriodDB.effective_date == eff,
                    )
                    .first()
                )
                if duplicate:
                    summary["rates_skipped"] += 1
                    continue
                db.add(
                    RatePeriodDB(
                        resource_id=resource.id,
                        rate_table=table,
                        standard_rate=rate["standard_rate"],
                        overtime_rate=rate["overtime_rate"],
                        cost_per_use=rate["cost_per_use"],
                        effective_date=eff,
                        rates_to=rates_to,
                        created_by=created_by,
                    )
                )
                summary["rates_created"] += 1
            db.flush()

        if dry_run:
            db.rollback()
        else:
            db.add(
                AuditLogDB(
                    entity_type="MASTER_DATA",
                    entity_id="schedule-import",
                    action="IMPORT_MPP",
                    changed_by=created_by,
                    details="Imported master data from schedule: " + ", ".join(f"{k}={v}" for k, v in summary.items()),
                )
            )
            db.commit()
    except Exception:
        db.rollback()
        raise

    return {**summary, "dry_run": dry_run, "committed": not dry_run}
