from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app


def test_project_creation_and_listing(tmp_path: Path):
    target = tmp_path / "generated-project"
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/projects",
            json={
                "name": "Generated Project",
                "goal": "Validate the local project workflow",
                "description": "A test project",
                "path": str(target),
                "kind": "new",
            },
        )
        assert response.status_code == 200, response.text
        project = response.json()
        assert project["slug"] == "generated-project"
        assert target.is_dir()
        assert (target / ".git").is_dir()

        projects = client.get("/api/v1/projects")
        assert projects.status_code == 200
        assert [item["id"] for item in projects.json()] == [project["id"]]


def test_health_and_settings_are_local():
    with TestClient(app) as client:
        assert client.get("/api/health").json() == {"status": "ok"}
        settings = client.get("/api/v1/settings")
        assert settings.status_code == 200
        payload = settings.json()
        assert payload["data_dir"]
        assert payload["default_projects_root"]


def test_operation_log_is_listed_with_jobs(tmp_path: Path):
    target = tmp_path / "logged-project"
    with TestClient(app) as client:
        project = client.post(
            "/api/v1/projects",
            json={
                "name": "Logged Project",
                "goal": "Track operations",
                "path": str(target),
                "kind": "new",
            },
        ).json()
        response = client.post(
            "/api/v1/jobs/log",
            json={
                "project_id": project["id"],
                "kind": "operation",
                "message": "画布设计已保存",
            },
        )
        assert response.status_code == 200, response.text
        logged = response.json()
        assert logged["status"] == "completed"
        assert logged["progress"] == 100

        jobs = client.get(f"/api/v1/jobs?project_id={project['id']}")
        assert jobs.status_code == 200
        assert jobs.json()[0]["message"] == "画布设计已保存"
