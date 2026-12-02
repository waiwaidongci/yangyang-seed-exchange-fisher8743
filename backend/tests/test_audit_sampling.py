import pytest

from conftest import decide, make_shift, token


@pytest.fixture(scope="module")
def shift(client):
    return make_shift(client, "DESK-T01", 1.0)


def test_rate_out_of_range_rejected(client):
    headers = token(client, "analyst")
    for rate in (-0.1, 1.1, 2):
        response = client.post(
            "/api/audit/shifts", json={"desk": "DESK-R", "sampling_rate": rate}, headers=headers)
        assert response.status_code == 422, rate


def test_every_item_drawn_at_full_rate(client, shift):
    first = decide(client, shift["id"], "L-1", "release")
    assert first["sampled"] is True
    assert len(first["slips"]) == 1
    blind = first["slips"][0]
    assert blind["kind"] == "blind"
    assert blind["stratum"] == "release"
    assert blind["weight"] == pytest.approx(1.0)
    assert blind["status"] == "open"
    # Re-deciding the same label returns the same row and does not draw again.
    again = decide(client, shift["id"], "L-1", "release")
    assert again["created"] is False
    assert len(again["slips"]) == 1


def test_conflicting_verdict_is_rejected(client, shift):
    decide(client, shift["id"], "L-2", "release")
    response = client.post(
        "/api/audit/items",
        json={"shift_id": shift["id"], "item_ref": "L-2", "proxy_verdict": "rewrite"},
        headers=token(client, "analyst"),
    )
    assert response.status_code == 409


def test_zero_rate_never_draws(client):
    shift = make_shift(client, "DESK-ZERO", 0.0)
    item = decide(client, shift["id"], "L-1", "release")
    assert item["sampled"] is False
    assert item["slips"] == []


def test_draw_is_deterministic_per_shift(client):
    shift = make_shift(client, "DESK-DET", 0.5)
    first = decide(client, shift["id"], "D-1", "release")
    second = decide(client, shift["id"], "D-1", "release")
    assert first["sampled"] == second["sampled"]
