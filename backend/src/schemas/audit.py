from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.enums import ProxyVerdict, SlipKind, SlipStatus


class ShiftInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    desk: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    sampling_rate: float = Field(ge=0, le=1, allow_inf_nan=False)


class ShiftItem(BaseModel):
    id: UUID
    desk: str
    sampling_rate: float
    draw_seed: int
    opened_at: datetime
    opened_by: UUID


class ItemInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    shift_id: UUID
    item_ref: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    proxy_verdict: ProxyVerdict


class ItemRecord(BaseModel):
    id: UUID
    shift_id: UUID
    item_ref: str
    proxy_verdict: ProxyVerdict
    sampling_rate: float
    sampled: bool
    sampled_at: datetime


class SlipRecord(BaseModel):
    id: UUID
    item_id: UUID
    kind: SlipKind
    stratum: ProxyVerdict
    status: SlipStatus
    reviewer_id: UUID | None
    reviewer: str | None
    sampling_rate: float | None
    weight: float | None
    reassignments: int
    outcome: ProxyVerdict | None
    settled_at: datetime | None
    created_at: datetime


class ItemDetail(ItemRecord):
    desk: str | None = None
    created: bool | None = None
    slips: list[SlipRecord] = []


class ReceiptInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: ProxyVerdict


class ConfirmationRecord(BaseModel):
    id: int
    kind: Literal["view", "receipt"]
    item_id: UUID
    slip_id: UUID | None
    reviewer_id: UUID
    reviewer: str | None
    source: str | None
    client_key: str | None
    outcome: ProxyVerdict | None
    saw_proxy_verdict: bool | None
    accepted: bool | None
    confirmed_at: datetime


class Reassignment(BaseModel):
    slip_id: UUID
    reviewer: str | None
    pending_reviewer: bool


class ComplaintResult(BaseModel):
    item_id: UUID
    complaint: SlipRecord | None
    view: ConfirmationRecord
    reassigned: Reassignment | None


class StratumBounds(BaseModel):
    sampled: int
    settled: int
    open: int
    total_weight: float
    confirmed_error_weight: float
    open_weight: float
    lower: float | None
    upper: float | None


class Reading(BaseModel):
    target: str
    reverse_target: str
    weighting: str
    misrelease_rate: StratumBounds
    reverse_misrelease_rate: StratumBounds
    strata: dict[str, StratumBounds]


class ShiftDetail(ShiftItem):
    items: list[ItemRecord]
    reading: Reading
