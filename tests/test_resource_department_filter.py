"""
Department filter for AD enterprise resources in the New Project template:
- Only active AD resources from the selected departments are exported.
- Locally created resources (no AD UPN), project team members and task-assigned resources are always exported,
  so resources added in MS Project Desktop and imported back are not lost on later exports.
- Without a filter the export is unchanged (all active resources).
"""

import uuid
import xml.etree.ElementTree as ET

from backend.app.db.models import PortalUserDB, ProjectDB, ProjectTeamResourceDB, ResourceDB
from backend.app.models.schemas import ProjectAssignmentExportModel, ProjectTemplateRequest, ResourceModel
from backend.app.services.xml_generator import build_ms_project_xml

NS = {"p": "http://schemas.microsoft.com/project"}


def _res(rid, name, department=None, ad=True, active=True):
    return ResourceModel(
        id=rid,
        guid=f"00000000-0000-0000-0000-{rid:012d}",
        ad_upn=f"{name.lower().replace(' ', '.')}@garant.test" if ad else None,
        name=name,
        department=department,
        is_active=active,
        base_calendar_id=1,
    )


def _exported_names(xml_str):
    root = ET.fromstring(xml_str)
    return {r.find("p:Name", NS).text for r in root.findall("p:Resources/p:Resource", NS) if r.find("p:UID", NS).text != "0"}


def _generator_inputs(sample_calendar):
    resources = {
        r.id: r
        for r in (
            _res(1, "AD Welder", "Welding"),
            _res(2, "AD Electrician", "Electrical"),
            _res(3, "AD No Department", None),
            _res(4, "Local Subcontractor", "Electrical", ad=False),
            _res(5, "AD Team Member", "Electrical"),
            _res(6, "AD Assigned", "Electrical"),
            _res(7, "AD Inactive Welder", "Welding", active=False),
            _res(8, "AD Welder Mixed Case", "  welding "),
        )
    }
    return resources, {1: sample_calendar}


def _calendar():
    from backend.app.models.schemas import CalendarModel

    return CalendarModel(id=1, name="Standard", country_code="LT", is_base_calendar=True, base_calendar_uid=-1)


def test_generator_without_department_filter_exports_all_active_resources():
    resources, calendars = _generator_inputs(_calendar())
    req = ProjectTemplateRequest(project_title="No filter", calendar_id=1, selected_resource_ids=[5])
    names = _exported_names(build_ms_project_xml(req, calendars, resources))
    assert names == {
        "AD Welder", "AD Electrician", "AD No Department", "Local Subcontractor",
        "AD Team Member", "AD Assigned", "AD Welder Mixed Case",
    }


def test_generator_department_filter_keeps_selected_departments_local_team_and_assigned():
    resources, calendars = _generator_inputs(_calendar())
    req = ProjectTemplateRequest(
        project_title="Filtered",
        calendar_id=1,
        selected_resource_ids=[5],
        resource_departments=["WELDING"],
        assignments=[ProjectAssignmentExportModel(assignment_uid=1, task_uid=1, resource_uid=6)],
    )
    names = _exported_names(build_ms_project_xml(req, calendars, resources))
    assert names == {
        "AD Welder",              # selected department
        "AD Welder Mixed Case",   # case/whitespace-insensitive match
        "Local Subcontractor",    # locally created: always exported
        "AD Team Member",         # project team member
        "AD Assigned",            # referenced by an assignment
    }
    assert "AD Electrician" not in names        # other department
    assert "AD No Department" not in names      # AD resource without department is ignored
    assert "AD Inactive Welder" not in names    # inactive


def _ensure_pm(db_session):
    pm = db_session.query(PortalUserDB).filter(PortalUserDB.role == "PM").first()
    if not pm:
        pm = PortalUserDB(email="dept_filter_pm@garant.lt", display_name="Dept Filter PM", role="PM", source="LOCAL", is_active=True)
        db_session.add(pm)
        db_session.commit()
        db_session.refresh(pm)
    return pm


def _add_resource(db_session, name, department, ad=True):
    suffix = uuid.uuid4().hex[:8]
    res = ResourceDB(
        name=f"{name} {suffix}",
        department=department,
        ad_upn=f"{name.lower().replace(' ', '.')}.{suffix}@garant.test" if ad else None,
        email=f"{name.lower().replace(' ', '.')}.{suffix}@garant.test" if ad else None,
        is_active=True,
        base_calendar_id=1,
    )
    db_session.add(res)
    db_session.commit()
    db_session.refresh(res)
    return res


def _export_names(client, project_id):
    resp = client.get(f"/api/projects/{project_id}/template/xml")
    assert resp.status_code == 200, resp.text
    return _exported_names(resp.content.decode("utf-8"))


def test_departments_endpoint_lists_distinct_ad_departments(client, db_session):
    dept = f"Hull Repair {uuid.uuid4().hex[:6]}"
    _add_resource(db_session, "Hull Fitter", dept)
    _add_resource(db_session, "Hull Fitter Two", dept.upper())
    local_only = f"Local Only Dept {uuid.uuid4().hex[:6]}"
    _add_resource(db_session, "Local Painter", local_only, ad=False)

    resp = client.get("/api/resources/departments")
    assert resp.status_code == 200
    departments = resp.json()
    assert sum(1 for d in departments if d.lower() == dept.lower()) == 1
    assert local_only not in departments
    assert departments == sorted(departments, key=str.lower)


def test_project_department_filter_is_persisted_and_survives_desktop_import(client, db_session):
    pm = _ensure_pm(db_session)
    in_dept = f"Mechanical {uuid.uuid4().hex[:6]}"
    out_dept = f"Electrical {uuid.uuid4().hex[:6]}"
    mech = _add_resource(db_session, "Mech Fitter", in_dept)
    elec = _add_resource(db_session, "Elec Tech", out_dept)
    elec_desktop = _add_resource(db_session, "Elec Desktop Pick", out_dept)
    local = _add_resource(db_session, "Local Crane", None, ad=False)

    erp = f"26-D{uuid.uuid4().hex[:5].upper()}"
    resp = client.post(
        "/api/projects",
        json={
            "erp_number": erp,
            "name": f"Department filter {erp}",
            "owner": pm.display_name,
            "calendar_id": 1,
            "budget_cost": 0.0,
            "team_resource_ids": [mech.id],
            "resource_departments": [f"  {in_dept.upper()} ", in_dept],
        },
    )
    assert resp.status_code == 201, resp.text
    project_id = resp.json()["id"]

    proj = db_session.query(ProjectDB).filter(ProjectDB.id == project_id).first()
    db_session.refresh(proj)
    assert proj.resource_departments is not None and in_dept.upper() in proj.resource_departments

    names = _export_names(client, project_id)
    assert mech.name in names
    assert local.name in names
    assert elec.name not in names
    assert elec_desktop.name not in names

    # Resources added in MS Project Desktop: a brand-new local resource and an existing AD resource
    # from a department outside the filter. After import they must stay in every later export.
    ns_url = NS["p"]

    def add(parent, tag, text=None):
        el = ET.SubElement(parent, f"{{{ns_url}}}{tag}")
        if text is not None:
            el.text = str(text)
        return el

    root = ET.Element(f"{{{ns_url}}}Project")
    add(root, "Title", f"Department filter {erp}")
    res_el = add(root, "Resources")
    new_local_name = f"Desktop Added Rigger {uuid.uuid4().hex[:6]}"
    for uid, name, email, group in (
        (501, new_local_name, None, out_dept),
        (502, elec_desktop.name, elec_desktop.email, out_dept),
    ):
        r = add(res_el, "Resource")
        add(r, "UID", uid)
        add(r, "Name", name)
        add(r, "Type", 1)
        if email:
            add(r, "EmailAddress", email)
        add(r, "Group", group)
    tasks_el = add(root, "Tasks")
    t0 = add(tasks_el, "Task")
    add(t0, "UID", 0)
    add(t0, "ID", 0)
    add(t0, "Name", f"Department filter {erp}")
    add(t0, "Text1", erp)
    xml_bytes = ET.tostring(root, encoding="utf-8")

    imp = client.post(
        "/api/projects/import-mpp",
        data={"erp_number": erp},
        files={"file": ("desktop_update.xml", xml_bytes, "application/xml")},
    )
    assert imp.status_code == 200, imp.text
    assert imp.json()["action"] == "updated"

    team_ids = {
        row[0]
        for row in db_session.query(ProjectTeamResourceDB.resource_id).filter(ProjectTeamResourceDB.project_id == project_id).all()
    }
    assert elec_desktop.id in team_ids

    names_after = _export_names(client, project_id)
    assert new_local_name in names_after       # new local resource from Desktop
    assert elec_desktop.name in names_after    # AD resource from another department added in Desktop
    assert mech.name in names_after
    assert elec.name not in names_after        # filter still applies to untouched AD resources


def test_project_without_department_filter_exports_unchanged(client, db_session):
    pm = _ensure_pm(db_session)
    a = _add_resource(db_session, "Any Dept A", f"Dept A {uuid.uuid4().hex[:6]}")
    b = _add_resource(db_session, "Any Dept B", f"Dept B {uuid.uuid4().hex[:6]}")
    erp = f"26-N{uuid.uuid4().hex[:5].upper()}"
    resp = client.post(
        "/api/projects",
        json={"erp_number": erp, "name": f"No filter {erp}", "owner": pm.display_name, "calendar_id": 1, "team_resource_ids": [a.id]},
    )
    assert resp.status_code == 201, resp.text
    proj = db_session.query(ProjectDB).filter(ProjectDB.id == resp.json()["id"]).first()
    db_session.refresh(proj)
    assert proj.resource_departments is None

    names = _export_names(client, proj.id)
    assert a.name in names and b.name in names
