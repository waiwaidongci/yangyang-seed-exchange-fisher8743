import pytest

from conftest import decide, make_shift, token


def _blind(item):
    return [slip for slip in item["slips"] if slip["kind"] == "blind"][0]


def test_inverse_probability_weights_and_bounds(client):
    # p = 0.25, so every drawn blind slip weighs 4. Draw at least one label by
    # trying a handful of refs (the shift draw is deterministic per ref).
    shift = make_shift(client, "DESK-W01", 0.25)
    drawn = []
    for index in range(40):
        item = decide(client, shift["id"], f"W-{index}", "release")
        if item["sampled"]:
            drawn.append(item)
    assert drawn, "expected at least one draw at p=0.25"
    for item in drawn:
        assert _blind(item)["weight"] == pytest.approx(4.0)
        assert _blind(item)["sampling_rate"] == pytest.approx(0.25)

    reading = client.get(f"/api/audit/reading?shift_id={shift['id']}",
                         headers=token(client, "reader")).json()
    release = reading["strata"]["release"]
    assert release["sampled"] == len(drawn)
    assert release["open"] == len(drawn)
    assert release["total_weight"] == pytest.approx(4.0 * len(drawn))
    # All unresolved: the range spans the possible rates.
    assert release["lower"] == pytest.approx(0.0)
    assert reading["target"] == "proxy_release_should_have_been_rewrite"
    assert reading["weighting"] == "inverse_sampling_probability"


def test_settled_release_and_rewrite_strata_are_separate(client):
    shift = make_shift(client, "DESK-W02", 0.5)
    release_item = None
    rewrite_item = None
    for index in range(40):
        if release_item is None:
            candidate = decide(client, shift["id"], f"R-{index}", "release")
            if candidate["sampled"]:
                release_item = candidate
        if rewrite_item is None:
            candidate = decide(client, shift["id"], f"X-{index}", "rewrite")
            if candidate["sampled"]:
                rewrite_item = candidate
        if release_item and rewrite_item:
            break
    assert release_item and rewrite_item

    release_slip = _blind(release_item)
    rewrite_slip = _blind(rewrite_item)
    # Release label confirmed correct -> only lowers the upper bound.
    ok = client.post(
        f"/api/audit/slips/{release_slip['id']}/receipt",
        json={"outcome": "release"},
        headers={**token(client, release_slip["reviewer"]), "Idempotency-Key": "w-correct"},
    )
    assert ok.status_code == 200, ok.text
    # Rewrite label observed as rewrite -> not a misrelease in either direction.
    reverse = client.post(
        f"/api/audit/slips/{rewrite_slip['id']}/receipt",
        json={"outcome": "rewrite"},
        headers={**token(client, rewrite_slip["reviewer"]), "Idempotency-Key": "w-reverse"},
    )
    assert reverse.status_code == 200, reverse.text

    reading = client.get(f"/api/audit/reading?shift_id={shift['id']}",
                         headers=token(client, "reader")).json()
    release = reading["strata"]["release"]
    assert release["settled"] == 1
    assert release["lower"] == pytest.approx(0.0)
    assert release["upper"] == pytest.approx(0.0)

    rewrite = reading["strata"]["rewrite"]
    assert rewrite["settled"] == 1
    assert rewrite["lower"] == pytest.approx(0.0)
    assert rewrite["upper"] == pytest.approx(0.0)


def test_receipt_retry_does_not_double_count(client):
    shift = make_shift(client, "DESK-W03", 1.0)
    item = decide(client, shift["id"], "RETRY-1", "release")
    slip = _blind(item)
    headers = {**token(client, slip["reviewer"]), "Idempotency-Key": "retry-key-1"}
    first = client.post(f"/api/audit/slips/{slip['id']}/receipt", json={"outcome": "rewrite"},
                        headers=headers)
    assert first.status_code == 200, first.text
    second = client.post(f"/api/audit/slips/{slip['id']}/receipt", json={"outcome": "rewrite"},
                         headers=headers)
    assert second.status_code == 200, second.text
    # Same confirmation, not a second one.
    assert second.json()["id"] == first.json()["id"]

    reading = client.get(f"/api/audit/reading?shift_id={shift['id']}",
                         headers=token(client, "reader")).json()
    release = reading["strata"]["release"]
    assert release["settled"] == 1
    assert release["total_weight"] == pytest.approx(1.0)
    assert release["lower"] == pytest.approx(1.0)
    assert release["upper"] == pytest.approx(1.0)


def test_conflicting_receipt_after_settlement_rejected(client):
    shift = make_shift(client, "DESK-W04", 1.0)
    item = decide(client, shift["id"], "CONFLICT-1", "release")
    slip = _blind(item)
    first = client.post(
        f"/api/audit/slips/{slip['id']}/receipt", json={"outcome": "rewrite"},
        headers={**token(client, slip["reviewer"]), "Idempotency-Key": "c-first"},
    )
    assert first.status_code == 200, first.text
    other = client.post(
        f"/api/audit/slips/{slip['id']}/receipt", json={"outcome": "release"},
        headers={**token(client, slip["reviewer"]), "Idempotency-Key": "c-second"},
    )
    assert other.status_code == 409
    assert other.json()["code"] == "slip_settled"


def test_reading_filters_by_desk(client):
    desk = "DESK-W05"
    shift = make_shift(client, desk, 1.0)
    item = decide(client, shift["id"], "DESK-1", "release")
    assert client.get(f"/api/audit/reading?desk={desk}", headers=token(client, "reader")).json()[
        "strata"]["release"]["sampled"] == 1
    other = client.get("/api/audit/reading?desk=DESK-NOPE", headers=token(client, "reader")).json()
    assert other["strata"]["release"]["sampled"] == 0
    assert other["strata"]["release"]["lower"] is None
