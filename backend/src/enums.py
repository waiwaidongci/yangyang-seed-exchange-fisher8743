from enum import StrEnum


class Role(StrEnum):
    ANALYST = "analyst"
    REVIEWER = "reviewer"
    READER = "reader"


class RunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Verdict(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class ProxyVerdict(StrEnum):
    RELEASE = "release"
    REWRITE = "rewrite"


class SlipKind(StrEnum):
    BLIND = "blind"
    COMPLAINT = "complaint"


class SlipStatus(StrEnum):
    OPEN = "open"
    SETTLED = "settled"
