from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query

from src.enums import Role, SlipStatus
from src.security import current_user, require
from src.schemas.audit import (
    ComplaintResult, ConfirmationRecord, ItemDetail, ItemInput,
    ReceiptInput, Reading, ShiftDetail, ShiftInput, ShiftItem, SlipRecord,
)
from src.services import audit


router = APIRouter(prefix="/audit", tags=["Proxy-verdict audit"])


@router.post("/shifts", response_model=ShiftItem, status_code=201)
def open_shift(data: ShiftInput, user=Depends(require(Role.ANALYST))):
    return audit.open_shift(data, user["id"])


@router.get("/shifts", response_model=list[ShiftItem])
def list_shifts(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return audit.list_shifts(limit, offset)


@router.get("/shifts/{shift_id}", response_model=ShiftDetail)
def shift_detail(shift_id: UUID, _user=Depends(current_user)):
    return audit.shift_detail(shift_id)


@router.post("/items", response_model=ItemDetail, status_code=201)
def record_item(data: ItemInput, user=Depends(require(Role.ANALYST))):
    return audit.record_item(data, user["id"])


@router.get("/items/{item_id}", response_model=ItemDetail)
def item_detail(item_id: UUID, _user=Depends(current_user)):
    return audit.item_detail(item_id)


@router.post("/items/{item_id}/complaint", response_model=ComplaintResult)
def log_complaint(item_id: UUID, user=Depends(require(Role.REVIEWER))):
    return audit.log_complaint(item_id, user["id"])


@router.post("/items/{item_id}/view", response_model=ConfirmationRecord, status_code=201)
def confirm_view(
    item_id: UUID,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.REVIEWER)),
):
    return audit.confirm_view(item_id, user["id"], key)


@router.get("/slips", response_model=list[SlipRecord])
def list_slips(
    status: SlipStatus | None = None,
    shift_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return audit.list_slips(status, shift_id, limit, offset)


@router.post("/slips/{slip_id}/claim", response_model=SlipRecord)
def claim_slip(slip_id: UUID, user=Depends(require(Role.REVIEWER))):
    return audit.claim(slip_id, user["id"])


@router.post("/slips/{slip_id}/receipt", response_model=ConfirmationRecord)
def submit_receipt(
    slip_id: UUID,
    data: ReceiptInput,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=96)],
    user=Depends(require(Role.REVIEWER)),
):
    return audit.submit_receipt(slip_id, data, key, user["id"])


@router.get("/reading", response_model=Reading)
def reading(
    shift_id: UUID | None = None,
    desk: Annotated[str | None, Query(min_length=1, max_length=32)] = None,
    _user=Depends(current_user),
):
    return audit.reading(shift_id, desk)
