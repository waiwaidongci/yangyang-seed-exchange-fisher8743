import pytest

from conftest import decide, make_shift, token


@pytest.fixture(scope="module")
def collided(client):
    shift = make_shift(client, "DESK-C01", 1.0)
    item = decide(client, shift["id"], "C-1", "release")
    return shift, item


def test_complaint_sees_verdict_and_keeps_slip(client, collided):
    _, item = collided
    slip = item["slips"][0]
    assert slip["reviewer"] is not None

    # That same reviewer logs a complaint: they now see the verdict.
    response = client.post(
        f"/api/audit/items/{item['id']}/complaint", headers=token(client, slip["reviewer"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["complaint"]["kind"] == "complaint"
    assert result["view"]["source"] == "complaint"
    # The collided blind slip must move to a different reviewer.
    assert result["reassigned"]["slip_id"] == slip["id"]
    assert result["reassigned"]["reviewer"] != slip["reviewer"]

    after = client.get(f"/api/audit/items/{item['id']}", headers=token(client, "reader")).json()
    blind = [s for s in after["slips"] if s["kind"] == "blind"][0]
    assert blind["reviewer"] == result["reassigned"]["reviewer"]
    assert blind["reassignments"] == 1
    assert blind["status"] == "open"
    # The original draw still counts: same weight, still in the strata.
    assert blind["weight"] == pytest.approx(1.0)

    reading = client.get(f"/api/audit/reading?shift_id={item['shift_id']}",
                         headers=token(client, "reader")).json()
    release = reading["strata"]["release"]
    assert release["sampled"] == 1
    assert release["open"] == 1


def test_former_holder_cannot_return_reassigned_blind(client, collided):
    _, item = collided
    after = client.get(f"/api/audit/items/{item['id']}", headers=token(client, "reader")).json()
    blind = [s for s in after["slips"] if s["kind"] == "blind"][0]
    original = item["slips"][0]["reviewer"]
    response = client.post(
        f"/api/audit/slips/{blind['id']}/receipt",
        json={"outcome": "rewrite"},
        headers={**token(client, original), "Idempotency-Key": "former-holder-1"},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "slip_assigned"


def test_complaint_always_accepts_receipt(client, collided):
    _, item = collided
    slips = client.get(f"/api/audit/items/{item['id']}", headers=token(client, "reader")).json()["slips"]
    complaint = [s for s in slips if s["kind"] == "complaint"][0]
    # The reviewer who saw the verdict may still close the complaint.
    response = client.post(
        f"/api/audit/slips/{complaint['id']}/receipt",
        json={"outcome": "rewrite"},
        headers={**token(client, "reviewer"), "Idempotency-Key": "complaint-close"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["accepted"] is True


def test_view_before_receipt_breaks_blind(client):
    shift = make_shift(client, "DESK-C02", 1.0)
    item = decide(client, shift["id"], "C-2", "release")
    slip = item["slips"][0]
    holder = slip["reviewer"]

    # The holder confirms seeing the verdict, then hands the slip back.
    view = client.post(
        f"/api/audit/items/{item['id']}/view",
        headers={**token(client, holder), "Idempotency-Key": "view-1"},
    )
    assert view.status_code == 201, view.text
    receipt = client.post(
        f"/api/audit/slips/{slip['id']}/receipt", json={"outcome": "rewrite"},
        headers={**token(client, holder), "Idempotency-Key": "blind-receipt-1"},
    )
    assert receipt.status_code == 200, receipt.text
    body = receipt.json()
    assert body["saw_proxy_verdict"] is True
    # The blind result is compromised: logged but never settles the slip.
    assert body["accepted"] is False

    after = client.get(f"/api/audit/items/{item['id']}", headers=token(client, "reader")).json()
    blind = [s for s in after["slips"] if s["kind"] == "blind"][0]
    assert blind["status"] == "open"
    assert blind["reviewer"] != holder
    assert blind["reassignments"] == 1


def test_receipt_before_view_is_blind_and_settles(client):
    shift = make_shift(client, "DESK-C03", 1.0)
    item = decide(client, shift["id"], "C-3", "release")
    slip = item["slips"][0]
    holder = slip["reviewer"]

    # Receipt lands before any view: the reviewer had not seen the verdict.
    receipt = client.post(
        f"/api/audit/slips/{slip['id']}/receipt", json={"outcome": "rewrite"},
        headers={**token(client, holder), "Idempotency-Key": "blind-receipt-2"},
    )
    assert receipt.status_code == 200, receipt.text
    assert receipt.json()["saw_proxy_verdict"] is False
    assert receipt.json()["accepted"] is True

    after = client.get(f"/api/audit/items/{item['id']}", headers=token(client, "reader")).json()
    blind = [s for s in after["slips"] if s["kind"] == "blind"][0]
    assert blind["status"] == "settled"
    assert blind["outcome"] == "rewrite"

    reading = client.get(f"/api/audit/reading?shift_id={item['shift_id']}",
                         headers=token(client, "reader")).json()
    release = reading["strata"]["release"]
    assert release["settled"] == 1
    # One settled release label found to need rewrite: lower == upper == weight / weight.
    assert release["lower"] == pytest.approx(1.0)
    assert release["upper"] == pytest.approx(1.0)
