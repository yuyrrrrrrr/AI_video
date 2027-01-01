import uuid

from app.config import get_settings


def _create_project(client, name: str = "中医馆宣传片") -> dict:
    response = client.post("/api/v1/projects", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def test_project_crud_lifecycle(client):
    created = _create_project(client)
    assert created["name"] == "中医馆宣传片"
    assert created["content_category"] is None
    project_id = created["id"]

    listed = client.get("/api/v1/projects")
    assert listed.status_code == 200
    assert [p["id"] for p in listed.json()] == [project_id]

    opened = client.get(f"/api/v1/projects/{project_id}")
    assert opened.status_code == 200
    assert opened.json()["name"] == "中医馆宣传片"
    assert opened.json()["clips"] == []

    renamed = client.patch(f"/api/v1/projects/{project_id}", json={"name": "  秋季艾灸体验  "})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "秋季艾灸体验"
    assert client.get(f"/api/v1/projects/{project_id}").json()["name"] == "秋季艾灸体验"

    deleted = client.delete(f"/api/v1/projects/{project_id}")
    assert deleted.status_code == 204

    missing = client.get(f"/api/v1/projects/{project_id}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "project_not_found"
    assert client.get("/api/v1/projects").json() == []
    assert client.patch(f"/api/v1/projects/{project_id}", json={"name": "x"}).status_code == 404
    assert client.delete(f"/api/v1/projects/{project_id}").status_code == 404


def test_project_name_validation(client):
    empty = client.post("/api/v1/projects", json={"name": "   "})
    assert empty.status_code == 422
    assert empty.json()["error"]["code"] == "validation_error"

    project_id = _create_project(client)["id"]
    blank_rename = client.patch(f"/api/v1/projects/{project_id}", json={"name": ""})
    assert blank_rename.status_code == 422
    assert client.patch(f"/api/v1/projects/{project_id}", json={"name": "x" * 101}).status_code == 422

    unknown = client.patch(f"/api/v1/projects/{uuid.uuid4()}", json={"name": "合法名称"})
    assert unknown.status_code == 404


def test_projects_persist_across_app_recreation(app_env):
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app()) as first_client:
        project_id = _create_project(first_client, "重启后仍在")["id"]

    get_settings.cache_clear()
    with TestClient(create_app()) as second_client:
        opened = second_client.get(f"/api/v1/projects/{project_id}")
        assert opened.status_code == 200
        assert opened.json()["name"] == "重启后仍在"
