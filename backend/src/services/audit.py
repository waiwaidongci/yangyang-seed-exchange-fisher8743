"""Proxy-verdict audit: shift sampling, blind slips, complaints and read-back.

Ordering and collision rules, in one place:

* A shift fixes one sampling probability. Every proxy-decided label is drawn
  independently; a drawn label gets exactly one blind slip.
* Complaints always see the proxy verdict. Recording a complaint writes a
  complaint-source view confirmation for the acting reviewer.
* When a blind slip and a complaint collide on one label, the complaint is
  handled as usual. If the blind slip's holder has already seen the verdict, the
  blind slip moves to a different reviewer. The original draw still counts, so
  the slip keeps its inverse-probability weight.
* Views and receipts share one ordered confirmation log. Whether a reviewer
  "has seen" the verdict is decided by that log's order, so concurrent views and
  receipts are classified by confirmation order, not by request arrival.
* A receipt retries idempotently on its client key and never counts twice.
"""
import secrets

from psycopg.errors import UniqueViolation

from src.database import pool
from src.domain import audit as domain
from src.enums import ProxyVerdict, SlipKind, SlipStatus
from src.errors import Problem
from src.models import audit as events
from src.models import audit_store as store


def _seed():
    return secrets.randbits(63)


def open_shift(data, actor_id):
    rate = domain.validate_rate(data.sampling_rate)
    with pool.connection() as conn:
        shift = store.insert_shift(conn, data.desk, rate, _seed(), actor_id)
        events.record(conn, actor_id, "audit.shift_opened", shift["id"],
                      {"desk": data.desk, "sampling_rate": rate})
        return shift


def list_shifts(limit, offset):
    with pool.connection() as conn:
        return store.latest_shifts(conn, limit, offset)


def shift_detail(shift_id):
    with pool.connection() as conn:
        shift = store.retrieve_shift(conn, shift_id)
        if shift is None:
            raise Problem(404, "shift_missing", "Audit shift was not found.")
        items = store.items_by_shift(conn, shift_id, 10000, 0)
        entries = store.blind_entries(conn, shift_id=shift_id)
    return {**shift, "items": items, "reading": domain.estimate(entries)}


def record_item(data, actor_id):
    verdict = ProxyVerdict(data.proxy_verdict)
    with pool.connection() as conn:
        shift = store.retrieve_shift(conn, data.shift_id, lock=True)
        if shift is None:
            raise Problem(404, "shift_missing", "Audit shift was not found.")
        existing = store.find_item(conn, shift["id"], data.item_ref)
        if existing is not None:
            if existing["proxy_verdict"] != verdict.value:
                raise Problem(409, "item_conflict", "That label was already decided differently.")
            return {**store.retrieve_item_detail(conn, existing["id"]),
                    "created": False, "slips": store.slips_for_item(conn, existing["id"])}
        sampled = domain.draw(shift["sampling_rate"], shift["draw_seed"], data.item_ref)
        item = store.insert_item(conn, shift, data.item_ref, verdict.value, sampled)
        if sampled:
            # A freshly decided label has no views yet, so any reviewer may take
            # the blind slip. The least-loaded one is preferred.
            reviewer = store.any_reviewer(conn)
            store.insert_slip(
                conn, item["id"], SlipKind.BLIND.value, verdict.value,
                reviewer_id=reviewer["id"] if reviewer else None,
                sampling_rate=item["sampling_rate"],
                weight=domain.inverse_weight(item["sampling_rate"]),
            )
        events.record(conn, actor_id, "audit.item_decided", item["id"],
                      {"shift_id": str(shift["id"]), "item_ref": data.item_ref,
                       "proxy_verdict": verdict.value, "sampled": sampled})
        return {**store.retrieve_item_detail(conn, item["id"]),
                "created": True, "slips": store.slips_for_item(conn, item["id"])}


def item_detail(item_id):
    with pool.connection() as conn:
        detail = store.retrieve_item_detail(conn, item_id)
        if detail is None:
            raise Problem(404, "item_missing", "Audit label was not found.")
        return {**detail, "slips": store.slips_for_item(conn, item_id)}


def list_slips(status, shift_id, limit, offset):
    with pool.connection() as conn:
        return store.list_slips(conn, status, shift_id, limit, offset)


def _lock_item(conn, item_id):
    # Serializes view and receipt confirmation on one label so the confirmation
    # log has a well-defined order under concurrent requests.
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))",
                 (str(item_id), "audit-confirmation"))


def log_complaint(item_id, reviewer_id):
    """Complaint handling sees the proxy verdict; a complaint slip is kept."""
    with pool.connection() as conn:
        _lock_item(conn, item_id)
        item = store.retrieve_item(conn, item_id, lock=True)
        if item is None:
            raise Problem(404, "item_missing", "Audit label was not found.")
        complaint = store.insert_complaint(conn, item_id, item["proxy_verdict"])
        if complaint is None:
            complaint = store.retrieve_complaint(conn, item_id)
        view = store.find_complaint_view(conn, item_id, reviewer_id)
        if view is None:
            view = store.add_view(conn, item_id, reviewer_id, "complaint", None)
        reassigned = _protect_blind(conn, item_id)
        events.record(conn, reviewer_id, "audit.complaint_logged", item_id,
                      {"reassigned_slip": str(reassigned["slip_id"]) if reassigned else None,
                       "reassigned_to": reassigned["reviewer"] if reassigned else None})
        return {"item_id": item_id, "complaint": complaint, "view": view, "reassigned": reassigned}


def _protect_blind(conn, item_id):
    """Move a blind slip off a reviewer who has already seen the verdict.

    The draw is untouched: the slip stays open with its original weight and only
    its holder changes, so the collided item still counts exactly once.
    """
    blind = store.open_blind(conn, item_id)
    if blind is None or blind["reviewer_id"] is None:
        return None
    if not store.has_view(conn, item_id, blind["reviewer_id"]):
        return None
    replacement = store.choose_reviewer(conn, item_id, blind["reviewer_id"])
    if replacement is None:
        store.reassign_slip(conn, blind["id"], None)
        return {"slip_id": blind["id"], "reviewer": None, "pending_reviewer": True}
    store.reassign_slip(conn, blind["id"], replacement["id"])
    return {"slip_id": blind["id"], "reviewer": replacement["username"], "pending_reviewer": False}


def confirm_view(item_id, reviewer_id, client_key):
    with pool.connection() as conn:
        _lock_item(conn, item_id)
        item = store.retrieve_item(conn, item_id)
        if item is None:
            raise Problem(404, "item_missing", "Audit label was not found.")
        existing = store.find_view(conn, item_id, reviewer_id, client_key)
        if existing is not None:
            return existing
        try:
            return store.add_view(conn, item_id, reviewer_id, "manual", client_key)
        except UniqueViolation:
            found = store.find_view(conn, item_id, reviewer_id, client_key)
            if found is None:
                raise
            return found


def claim(slip_id, reviewer_id):
    """Take an unassigned blind slip if this reviewer has not seen the verdict."""
    with pool.connection() as conn:
        slip = store.retrieve_slip(conn, slip_id)
        if slip is None:
            raise Problem(404, "slip_missing", "Review slip was not found.")
        if slip["kind"] != SlipKind.BLIND.value:
            raise Problem(409, "not_blind", "Only a blind slip can be claimed.")
        _lock_item(conn, slip["item_id"])
        slip = store.retrieve_slip(conn, slip_id, lock=True)
        if slip["status"] != SlipStatus.OPEN.value:
            raise Problem(409, "slip_settled", "This slip is already settled.")
        if slip["reviewer_id"] is not None:
            if slip["reviewer_id"] == reviewer_id:
                return slip
            raise Problem(409, "slip_assigned", "This slip is assigned to another reviewer.")
        if store.claim_blind(conn, slip_id, reviewer_id) is None:
            raise Problem(409, "exposed", "You have already seen this label's verdict.")
        return store.retrieve_slip(conn, slip_id)


def submit_receipt(slip_id, data, key, reviewer_id):
    outcome = ProxyVerdict(data.outcome)
    with pool.connection() as conn:
        slip = store.retrieve_slip(conn, slip_id)
        if slip is None:
            raise Problem(404, "slip_missing", "Review slip was not found.")
        _lock_item(conn, slip["item_id"])
        slip = store.retrieve_slip(conn, slip_id, lock=True)
        retry = store.find_receipt(conn, slip_id, key)
        if retry is not None:
            # A retried receipt is the same confirmation; it never counts twice.
            return retry
        if slip["status"] == SlipStatus.SETTLED.value:
            raise Problem(409, "slip_settled", "This slip already has an accepted receipt.")
        if slip["reviewer_id"] is not None and slip["reviewer_id"] != reviewer_id:
            raise Problem(409, "slip_assigned", "This slip is assigned to another reviewer.")
        receipt = store.add_receipt(
            conn, slip_id, slip["item_id"], reviewer_id, outcome.value, key,
            saw=False, accepted=False,
        )
        # Confirmation order, not request arrival, decides whether the reviewer
        # had already seen the verdict when handing the slip back.
        saw = store.view_before(conn, slip["item_id"], reviewer_id, receipt["id"]) is not None
        accepted = slip["kind"] == SlipKind.COMPLAINT.value or not saw
        store.classify_receipt(conn, receipt["id"], saw, accepted)
        if accepted:
            store.settle_slip(conn, slip_id, reviewer_id, outcome.value)
        else:
            # A blind slip returned by someone who saw the verdict cannot stay
            # blind; hand it to a different reviewer. The draw still counts.
            _protect_blind(conn, slip["item_id"])
        events.record(conn, reviewer_id, "audit.receipt_confirmed", slip_id,
                      {"outcome": outcome.value, "accepted": accepted, "saw_proxy_verdict": saw})
        return store.retrieve_confirmation(conn, receipt["id"])


def reading(shift_id=None, desk=None):
    with pool.connection() as conn:
        if shift_id is not None and store.retrieve_shift(conn, shift_id) is None:
            raise Problem(404, "shift_missing", "Audit shift was not found.")
        entries = store.blind_entries(conn, shift_id=shift_id, desk=desk)
    return domain.estimate(entries)
