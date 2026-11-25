"""
Persistence of schedule-derived data: project tasks (with predecessor links) and portal master data
(resources, cost rate tables A-E, base calendars, custom field definitions) imported from an MPP/MSPDI file.
"""

from datetime import date
import json
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from backend.app.db.models import (
    AuditLogDB,
    CalendarDB,
    CalendarExceptionDB,
    CalendarWeekdayDB,
    CalendarWorkingShiftDB,
    CustomFieldDB,
    ProjectAssignmentDB,
    ProjectDB,
    ProjectTaskDB,
    ProjectTaskLinkDB,
    ProjectTeamResourceDB,
    RatePeriodDB,
    ResourceDB,
    ResourceFieldValueDB,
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


def replace_project_tasks(
    db: Session,
    project_id: int,
    tasks: Optional[List[Dict[str, Any]]],
    cal_uid_map: Optional[Dict[int, int]] = None,
) -> int:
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

    cal_map = cal_uid_map or {}
    seen_uids = set()
    for t in tasks:
        if t["uid"] in seen_uids:
            continue
        seen_uids.add(t["uid"])
        raw_cal_uid = t.get("calendar_uid")
        mapped_cal_uid = cal_map.get(raw_cal_uid) if raw_cal_uid is not None else None
        ext_attrs = t.get("extended_attributes") or []
        ext_attrs_json = json.dumps(ext_attrs, ensure_ascii=False) if ext_attrs else None

        row = ProjectTaskDB(
            project_id=project_id,
            task_uid=t["uid"],
            task_id=t.get("id"),
            name=(t.get("name") or "")[:500],
            wbs=t.get("wbs"),
            outline_number=t.get("outline_number"),
            outline_level=t.get("outline_level") or 1,
            task_type=t.get("task_type") if t.get("task_type") is not None else 0,
            is_summary=bool(t.get("is_summary")),
            is_milestone=bool(t.get("is_milestone")),
            is_manual=bool(t.get("is_manual")),
            is_active=bool(t.get("is_active", True)),
            start_date=t.get("start"),
            finish_date=t.get("finish"),
            actual_start=t.get("actual_start"),
            actual_finish=t.get("actual_finish"),
            baseline_start=t.get("baseline_start"),
            baseline_finish=t.get("baseline_finish"),
            duration_hours=t.get("duration_hours") or 0.0,
            work_hours=t.get("work_hours") or 0.0,
            actual_work_hours=t.get("actual_work_hours") or 0.0,
            remaining_work_hours=t.get("remaining_work_hours") or 0.0,
            percent_complete=t.get("percent_complete") or 0.0,
            percent_work_complete=t.get("percent_work_complete") or 0.0,
            cost=t.get("cost") or 0.0,
            actual_cost=t.get("actual_cost") or 0.0,
            baseline_cost=t.get("baseline_cost") or 0.0,
            fixed_cost=t.get("fixed_cost") or 0.0,
            constraint_type=t.get("constraint_type") or 0,
            constraint_date=t.get("constraint_date"),
            deadline=t.get("deadline"),
            priority=t.get("priority"),
            calendar_uid=mapped_cal_uid,
            notes=t.get("notes"),
            extended_attributes_json=ext_attrs_json,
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


def replace_project_assignments(
    db: Session,
    project_id: int,
    assignments: Optional[List[Dict[str, Any]]],
    res_uid_map: Optional[Dict[int, int]] = None,
    has_tasks: bool = False,
) -> int:
    """
    Replaces the stored task-to-resource assignments of a project from the latest schedule.
    If the schedule has neither tasks nor assignments, existing assignments are left untouched.
    Returns the number of stored assignments.
    """
    if not assignments and not has_tasks:
        return 0

    db.query(ProjectAssignmentDB).filter(ProjectAssignmentDB.project_id == project_id).delete(synchronize_session=False)
    if not assignments:
        return 0

    res_map = res_uid_map or {}
    count = 0
    for idx, a in enumerate(assignments, start=1):
        file_res_uid = a.get("resource_uid")
        portal_res_id = res_map.get(file_res_uid) if file_res_uid is not None else None
        if portal_res_id is None and file_res_uid is not None:
            # Fallback: check if file_res_uid directly matches an existing portal resource ID
            if db.query(ResourceDB.id).filter(ResourceDB.id == file_res_uid).first():
                portal_res_id = file_res_uid

        row = ProjectAssignmentDB(
            project_id=project_id,
            assignment_uid=a.get("uid") or idx,
            task_uid=a["task_uid"],
            resource_id=portal_res_id,
            resource_uid=file_res_uid,
            units=a.get("units") if a.get("units") is not None else 1.0,
            work_hours=a.get("work_hours") or 0.0,
            actual_work_hours=a.get("actual_work_hours") or 0.0,
            remaining_work_hours=a.get("remaining_work_hours") or 0.0,
            cost=a.get("cost") or 0.0,
            actual_cost=a.get("actual_cost") or 0.0,
            baseline_cost=a.get("baseline_cost") or 0.0,
            start_date=a.get("start"),
            finish_date=a.get("finish"),
            cost_rate_table=a.get("cost_rate_table") or 0,
            percent_work_complete=a.get("percent_work_complete") or 0.0,
        )
        db.add(row)
        count += 1
    return count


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


def _sync_master_data_core(
    db: Session,
    parsed: Dict[str, Any],
    created_by: str,
) -> Tuple[Dict[str, int], Dict[int, int], Dict[int, int]]:
    """
    Core non-destructive master data upsert used both by the standalone master data import
    endpoint and by full project upload/update synchronization.
    Returns (summary, file_cal_uid_to_portal_cal_id, file_res_uid_to_portal_res_id).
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
    uid_to_cal_id = _import_calendars(db, parsed, summary)
    _import_custom_fields(db, parsed, summary)
    db.flush()

    cf_by_field_id = {cf.field_id: cf for cf in db.query(CustomFieldDB).all()}
    uid_to_res_id: Dict[int, int] = {}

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

        if res.get("uid") is not None:
            uid_to_res_id[res["uid"]] = resource.id

        # Upsert missing resource extended attribute values
        for ea in res.get("extended_attributes") or []:
            cf = cf_by_field_id.get(str(ea["field_id"]))
            if not cf:
                continue
            existing_fv = (
                db.query(ResourceFieldValueDB)
                .filter(
                    ResourceFieldValueDB.resource_id == resource.id,
                    ResourceFieldValueDB.custom_field_id == cf.id,
                )
                .first()
            )
            if not existing_fv:
                db.add(
                    ResourceFieldValueDB(
                        resource_id=resource.id,
                        custom_field_id=cf.id,
                        value=str(ea["value"])[:500],
                    )
                )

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

    return summary, uid_to_cal_id, uid_to_res_id


def import_master_data(db: Session, parsed: Dict[str, Any], created_by: str, dry_run: bool = True) -> Dict[str, Any]:
    """
    Upserts calendars, custom field definitions, resources and their cost rate tables from a parsed schedule.
    Existing records (matched by name / email / field id / table+effective date) are never overwritten.
    With dry_run=True all changes are rolled back and only the summary is returned.
    """
    try:
        summary, _, _ = _sync_master_data_core(db, parsed, created_by)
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


def sync_project_schedule_data(
    db: Session,
    project: ProjectDB,
    parsed: Dict[str, Any],
    changed_by: str,
) -> Dict[str, Any]:
    """
    Synchronizes all schedule contents from an uploaded/imported MPP or MSPDI XML file
    into the portal database and binds them to `project` within the caller's transaction:
    - Custom base calendars (weekdays, shifts, exceptions) and project calendar binding
    - Custom field definitions and resource field values
    - Custom resources and Cost Rate Tables (A-E) + project team membership
    - Full task hierarchy (WBS, outline, dates, work, costs, baselines, constraints, notes, extended attrs, predecessors)
    - Task-to-resource assignments
    """
    master_summary, uid_to_cal_id, uid_to_res_id = _sync_master_data_core(db, parsed, changed_by)

    # Bind project calendar if the uploaded schedule specifies a base calendar
    proj_cal_uid = parsed.get("project_calendar_uid")
    if proj_cal_uid is not None and proj_cal_uid in uid_to_cal_id:
        project.calendar_id = uid_to_cal_id[proj_cal_uid]

    # Ensure all schedule resources are linked to the project's team
    existing_team_ids = {
        row[0]
        for row in db.query(ProjectTeamResourceDB.resource_id)
        .filter(ProjectTeamResourceDB.project_id == project.id)
        .all()
    }
    for portal_res_id in uid_to_res_id.values():
        if portal_res_id not in existing_team_ids:
            db.add(ProjectTeamResourceDB(project_id=project.id, resource_id=portal_res_id))
            existing_team_ids.add(portal_res_id)

    tasks_list = parsed.get("tasks") or []
    tasks_imported = replace_project_tasks(db, project.id, tasks_list, cal_uid_map=uid_to_cal_id)
    assignments_imported = replace_project_assignments(
        db,
        project.id,
        parsed.get("assignments"),
        res_uid_map=uid_to_res_id,
        has_tasks=bool(tasks_list),
    )

    return {
        "tasks_imported": tasks_imported,
        "assignments_imported": assignments_imported,
        "master_data_sync": master_summary,
    }
