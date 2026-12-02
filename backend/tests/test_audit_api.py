from tests.conftest import decide, make_shift, token


def test_shift_detail_includes_items_and_reading(client):
    shift = make_shift(client, "DESK-SD1", 1.0)
    item = decide(client, shift["id"], "SD-1", "release")
    detail = client.get(f"/api/audit/shifts/{shift['id']}", headers=token(client, "reader")).json()
    assert detail["desk"] == "DESK-SD1"
    assert [row["id"] for row in detail["items"]] == [item["id"]]
    assert detail["reading"]["strata"]["release"]["sampled"] == 1


def test_shift_listing(client):
    shift = make_shift(client, "DESK-SD2", 0.5)
    listed = client.get("/api/audit/shifts?limit=50", headers=token(client, "reader")).json()
    assert any(row["id"] == shift["id"] for row in listed)
    assert all(0 < row["sampling_rate"] <= 1 for row in listed)


def test_workflow_advertises_audit_sampling(client):
    body = client.get("/api/workflow").json()
    block = body["audit_sampling"]
    assert block["route"] == "/api/audit"
    assert block["weighting"] == "inverse_sampling_probability"
    assert block["target"] == "proxy_release_should_have_been_rewrite"


def test_unknown_shift_returns_404(client):
    headers = token(client, "reader")
    assert client.get("/api/audit/shifts/00000000-0000-0000-0000-000000000000",
                      headers=headers).status_code == 404
    assert client.get("/api/audit/reading?shift_id=00000000-0000-0000-0000-000000000000",
                      headers=headers).status_code == 404
