import pytest
from fastapi.testclient import TestClient
from app.main import app


def test_health_endpoint(client: TestClient):
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] in ("healthy", "degraded")
    assert "database" in data


def test_analyze_valid_code(client: TestClient):
    payload = {
        "title": "Pair Finder",
        "code": """def find_pairs(arr):
    n = len(arr)
    for i in range(n):
        for j in range(i + 1, n):
            print(arr[i], arr[j])
    return True
"""
    }
    response = client.post("/api/analyze", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert data["persistence_status"] == "saved"
    assert data["persistence_warning"] is None
    assert isinstance(data["submission_id"], str) and len(data["submission_id"]) > 0
    assert data["time_complexity"] == "O(n²)"
    assert data["confidence"] == "HIGH"
    assert "Two nested loops" in data["complexity_reasoning"]
    assert len(data["structure"]["nodes"]) > 0
    assert len(data["graph"]["growth_points"]) > 0


def test_analyze_recursive_range_reports_fixed_branching(client: TestClient):
    response = client.post("/api/analyze", json={
        "title": "Fixed recursive branching",
        "code": """def repeat(n):
    if n <= 0:
        return 0
    for _ in range(3):
        repeat(n - 1)
""",
    })

    assert response.status_code == 200
    data = response.json()
    assert data["time_complexity"] == "O(3^n)"
    assert data["recurrence"]["expression"] == "T(n) = 3T(n - 1) + Θ(1)"
    assert data["recurrence"]["branching_factor"] == 3


def test_analyze_syntax_error(client: TestClient):
    payload = {
        "title": "Syntax Bug",
        "code": "def foo(\n   print('missing parenthesis'"
    }
    response = client.post("/api/analyze", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is False
    assert data["error"] is not None
    assert data["error"]["line"] >= 1


def test_analyze_empty_code(client: TestClient):
    payload = {
        "title": "Empty Code",
        "code": "   "
    }
    response = client.post("/api/analyze", json=payload)
    assert response.status_code == 400


def test_history_endpoint(client: TestClient):
    response = client.get("/api/history")
    assert response.status_code == 200
    assert isinstance(response.json(), list)

@pytest.mark.parametrize("limit", [1, 100])
def test_history_accepts_boundary_limits(client: TestClient, limit: int):
    response = client.get(f"/api/history?limit={limit}")

    assert response.status_code == 200
    assert isinstance(response.json(), list)


@pytest.mark.parametrize("limit", [0, -1, -10, 101, 1000000])
def test_history_rejects_invalid_limits(client: TestClient, limit: int):
    response = client.get(f"/api/history?limit={limit}")

    assert response.status_code == 422


def test_history_default_limit(client: TestClient):
    response = client.get("/api/history")

    assert response.status_code == 200
    assert isinstance(response.json(), list)


def test_delete_history_item_removes_record_and_reports_missing(client: TestClient):
    """Contract used by the history drawer delete control (issue #49):
    204 on success, the record disappears from list and detail, and a second
    delete of the same record returns 404."""
    created = client.post("/api/analyze", json={"title": "Delete Me", "code": "def f():\n    return 1\n"})
    assert created.status_code == 200
    submission_id = created.json()["submission_id"]
    assert any(item["submission_id"] == submission_id for item in client.get("/api/history").json())

    deleted = client.delete(f"/api/history/{submission_id}")
    assert deleted.status_code == 204
    assert deleted.content == b""

    assert not any(item["submission_id"] == submission_id for item in client.get("/api/history").json())
    assert client.get(f"/api/history/{submission_id}").status_code == 404

    again = client.delete(f"/api/history/{submission_id}")
    assert again.status_code == 404
    assert again.json()["detail"] == "Submission not found."
