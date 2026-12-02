"""Concurrency of view and receipt on one label.

Both requests are issued at the same time. The service serializes them on the
label and decides exposure by confirmation-log order, so exactly one of two
things happens no matter which request the server receives first:

* the receipt is confirmed before the view: the blind result is accepted; or
* the view is confirmed before the receipt: the receipt is rejected and the
  blind slip moves to another reviewer.

The invariants under test are that a blind slip is never settled by a reviewer
who had already confirmed a view, and that the label is never counted twice.
"""
from concurrent.futures import ThreadPoolExecutor

import pytest

from conftest import decide, make_shift, token


def _race(client, item, slip_id, holder):
    view_headers = {**token(client, holder), "Idempotency-Key": f"race-view-{slip_id}"}
    receipt_headers = {**token(client, holder), "Idempotency-Key": f"race-receipt-{slip_id}"}

    def do_view():
        return client.post(f"/api/audit/items/{item['id']}/view", headers=view_headers)

    def do_receipt():
        return client.post(f"/api/audit/slips/{slip_id}/receipt",
                           json={"outcome": "rewrite"}, headers=receipt_headers)

    with ThreadPoolExecutor(max_workers=2) as pool:
        view_future = pool.submit(do_view)
        receipt_future = pool.submit(do_receipt)
        view = view_future.result()
        receipt = receipt_future.result()
    return view, receipt


def test_concurrent_view_and_receipt_never_settle_a_blind_slip(client):
    shift = make_shift(client, "DESK-RACE1", 1.0)
    item = decide(client, shift["id"], "RACE-1", "release")
    slip = [s for s in item["slips"] if s["kind"] == "blind"][0]
    view, receipt = _race(client, item, slip["id"], slip["reviewer"])
    assert view.status_code == 201, view.text
    assert receipt.status_code == 200, receipt.text

    body = receipt.json()
    after = client.get(f"/api/audit/items/{item['id']}", headers=token(client, "reader")).json()
    blind = [s for s in after["slips"] if s["kind"] == "blind"][0]

    if body["accepted"]:
        # The receipt was confirmed first; the slip is settled by a blind read.
        assert blind["status"] == "settled"
        assert body["saw_proxy_verdict"] is False
    else:
        # The view won; a compromised blind receipt cannot settle the slip.
        assert body["saw_proxy_verdict"] is True
        assert blind["status"] == "open"
        assert blind["reviewer"] != slip["reviewer"]

    reading = client.get(f"/api/audit/reading?shift_id={shift['id']}",
                         headers=token(client, "reader")).json()
    release = reading["strata"]["release"]
    # One drawn label, counted exactly once.
    assert release["sampled"] == 1


def test_repeated_concurrent_races_keep_invariants(client):
    for attempt in range(6):
        shift = make_shift(client, f"DESK-RACE-{attempt}", 1.0)
        item = decide(client, shift["id"], "RACE", "release")
        slip = [s for s in item["slips"] if s["kind"] == "blind"][0]
        view, receipt = _race(client, item, slip["id"], slip["reviewer"])
        assert view.status_code == 201
        assert receipt.status_code == 200
        after = client.get(f"/api/audit/items/{item['id']}", headers=token(client, "reader")).json()
        blind = [s for s in after["slips"] if s["kind"] == "blind"][0]
        if blind["status"] == "settled":
            assert receipt.json()["accepted"] is True
            assert receipt.json()["saw_proxy_verdict"] is False
        else:
            assert receipt.json()["accepted"] is False
            assert receipt.json()["saw_proxy_verdict"] is True
        reading = client.get(f"/api/audit/reading?shift_id={shift['id']}",
                             headers=token(client, "reader")).json()
        assert reading["strata"]["release"]["sampled"] == 1
