"""
Admin-only update of the MS Project resource type (Work / Material / Cost):
- Admin can change the type; the change is audited and reflected in GET /api/resources.
- Non-admin roles get 403; invalid values get 422; unknown resources get 404.
- A resource switched to Cost is exported as Type=0 + IsCostResource=1.
"""

import uuid
import xml.etree.ElementTree as ET

from backend.app.db.models import AuditLogDB, PortalUserDB, ResourceDB
from backend.app.models.enums import ResourceTypeEnum

NS = {"p": "http://schemas.microsoft.com/project"}
ADMIN = {"X-User-Role": "Admin", "X-User-Email": "admin@enterprise.com"}


def _add_resource(db_session):
    res = ResourceDB(name=f"Type Test {uuid.uuid4().hex[:8]}", is_active=True, base_calendar_id=1)
    db_session.add(res)
    db_session.commit()
    db_session.refresh(res)
    return res


def test_admin_can_change_resource_type(client, db_session):
    res = _add_resource(db_session)
    assert res.resource_type == ResourceTypeEnum.WORK

    resp = client.put(f"/api/resources/{res.id}/type", json={"resource_type": "Material"}, headers=ADMIN)
    assert resp.status_code == 200, resp.text
    assert resp.json()["resource_type"] == "Material"

    listed = {r["id"]: r for r in client.get("/api/resources").json()}
    assert listed[res.id]["resource_type"] == "Material"

    audit = (
        db_session.query(AuditLogDB)
        .filter(AuditLogDB.entity_id == str(res.id), AuditLogDB.action == "UPDATE_TYPE")
        .first()
    )
    assert audit is not None and "Work" in audit.details and "Material" in audit.details


def test_non_admin_cannot_change_resource_type(client, db_session):
    res = _add_resource(db_session)
    for role in ("ResourceManager", "PM", "FinanceManager"):
        resp = client.put(
            f"/api/resources/{res.id}/type",
            json={"resource_type": "Cost"},
            headers={"X-User-Role": role, "X-User-Email": f"{role.lower()}@enterprise.com"},
        )
        assert resp.status_code == 403, role
    db_session.refresh(res)
    assert res.resource_type == ResourceTypeEnum.WORK


def test_invalid_type_and_unknown_resource(client, db_session):
    res = _add_resource(db_session)
    assert client.put(f"/api/resources/{res.id}/type", json={"resource_type": "Equipment"}, headers=ADMIN).status_code == 422
    assert client.put("/api/resources/999999/type", json={"resource_type": "Cost"}, headers=ADMIN).status_code == 404


def test_cost_type_is_exported_as_cost_resource(client, db_session):
    res = _add_resource(db_session)
    assert client.patch(f"/api/resources/{res.id}/type", json={"resource_type": "Cost"}, headers=ADMIN).status_code == 200

    pm = db_session.query(PortalUserDB).filter(PortalUserDB.role == "PM").first()
    if not pm:
        pm = PortalUserDB(email="type_test_pm@garant.lt", display_name="Type Test PM", role="PM", source="LOCAL", is_active=True)
        db_session.add(pm)
        db_session.commit()
        db_session.refresh(pm)

    erp = f"26-T{uuid.uuid4().hex[:5].upper()}"
    resp = client.post(
        "/api/projects",
        json={
            "erp_number": erp,
            "name": f"Resource type {erp}",
            "owner": pm.display_name,
            "calendar_id": 1,
            "budget_cost": 0.0,
            "team_resource_ids": [res.id],
        },
    )
    assert resp.status_code == 201, resp.text

    xml = client.get(f"/api/projects/{resp.json()['id']}/template/xml")
    assert xml.status_code == 200, xml.text
    root = ET.fromstring(xml.content)
    exported = next(r for r in root.findall("p:Resources/p:Resource", NS) if r.findtext("p:Name", namespaces=NS) == res.name)
    assert exported.find("p:Type", NS).text == "0"
    assert exported.find("p:IsCostResource", NS).text == "1"
