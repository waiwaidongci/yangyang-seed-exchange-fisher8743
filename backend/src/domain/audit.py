"""Sampling, collision and inverse-probability bounds for proxy-verdict audits.

A desk fixes one sampling probability when it opens a shift. Every label it
proxy-decides (代判) is drawn independently with that probability; a drawn
label leaves one blind recheck slip (盲复核单). Complaints are recorded
separately and always see the proxy verdict.

When a blind slip and a complaint land on the same label, complaint handling
proceeds normally. A blind slip held by a reviewer who has already confirmed
seeing the proxy verdict cannot stay blind: it is handed to a different
reviewer, while the original draw still counts in the estimate.

Each blind slip carries the inverse of its original draw probability as weight.
Unresolved slips stay in the upper bound; settled slips leave the open mass and
move the bounds according to their observed outcome. Bounds are computed
separately for the proxy-release and proxy-rewrite strata.
"""
from hashlib import sha256
from math import isfinite


STRATA = ("release", "rewrite")
# The desk's question: among proxy-release labels, how many should have been
# returned for rewrite?  A proxy-rewrite label observed as release is tracked as
# the reverse rate.
TARGET = "proxy_release_should_have_been_rewrite"
REVERSE = "proxy_rewrite_should_have_been_release"
ERROR_OUTCOME = {"release": "rewrite", "rewrite": "release"}


def validate_rate(rate):
    if isinstance(rate, bool) or not isinstance(rate, (int, float)):
        raise ValueError("Sampling probability must be a number.")
    value = float(rate)
    if not isfinite(value) or value < 0.0 or value > 1.0:
        raise ValueError("Sampling probability must be between 0 and 1.")
    return value


def inverse_weight(rate):
    """Inverse of the original draw probability."""
    value = validate_rate(rate)
    if value <= 0.0:
        raise ValueError("A label can only be sampled when the shift probability is above 0.")
    return 1.0 / value


def draw(rate, seed, item_ref):
    """Deterministic Bernoulli draw, reproducible from the shift seed."""
    value = validate_rate(rate)
    if value <= 0.0:
        return False
    if value >= 1.0:
        return True
    digest = sha256(f"{seed}:{item_ref}".encode("utf-8")).digest()
    uniform = int.from_bytes(digest[:8], "big") / 2 ** 64
    return uniform < value


def stratum_bounds(entries, stratum):
    """Inverse-probability bounds for one proxy-verdict stratum.

    ``entries`` are blind-slip dicts with ``stratum``, ``weight``, ``status``
    and ``outcome``. A settled slip is a confirmed error when its outcome is the
    opposite of its proxy verdict; an open slip could still turn out either way
    and therefore sits in the upper bound.
    """
    subset = [entry for entry in entries if entry["stratum"] == stratum]
    total = sum(float(entry["weight"]) for entry in subset)
    confirmed = sum(
        float(entry["weight"]) for entry in subset
        if entry["status"] == "settled" and entry["outcome"] == ERROR_OUTCOME[stratum]
    )
    opened = sum(float(entry["weight"]) for entry in subset if entry["status"] == "open")
    settled = sum(1 for entry in subset if entry["status"] == "settled")
    if total <= 0.0:
        return {
            "sampled": len(subset), "settled": settled, "open": len(subset) - settled,
            "total_weight": 0.0, "confirmed_error_weight": 0.0, "open_weight": 0.0,
            "lower": None, "upper": None,
        }
    return {
        "sampled": len(subset),
        "settled": settled,
        "open": len(subset) - settled,
        "total_weight": round(total, 6),
        "confirmed_error_weight": round(confirmed, 6),
        "open_weight": round(opened, 6),
        # Confirmed errors raise the floor; still-open slips could be errors too.
        "lower": round(min(confirmed / total, 1.0), 6),
        "upper": round(min((confirmed + opened) / total, 1.0), 6),
    }


def estimate(entries):
    """Read-back payload for a shift or the whole desk.

    ``entries`` must contain blind slips only. Complaints never carry a sampling
    weight and never enter the estimate.
    """
    release = stratum_bounds(entries, "release")
    rewrite = stratum_bounds(entries, "rewrite")
    return {
        "target": TARGET,
        "reverse_target": REVERSE,
        "weighting": "inverse_sampling_probability",
        "misrelease_rate": release,
        "reverse_misrelease_rate": rewrite,
        "strata": {"release": release, "rewrite": rewrite},
    }
