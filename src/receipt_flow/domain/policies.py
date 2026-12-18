"""Configurable policies awaiting client decisions (brief §8.7)."""

from dataclasses import dataclass
from enum import StrEnum


class TextOnlyPolicy(StrEnum):
    """What to do with a purchase reported only as text (no document)."""

    REPORT = "report"
    DRAFT_TAGGED = "draft_tagged"


class MissingBuyerNifPolicy(StrEnum):
    """What to do when a document lacks the buyer's NIF."""

    REPORT = "report"
    DRAFT_TAGGED = "draft_tagged"


@dataclass(frozen=True, slots=True)
class ProcessingPolicies:
    """Policy settings for one environment."""

    text_only: TextOnlyPolicy = TextOnlyPolicy.REPORT
    missing_buyer_nif: MissingBuyerNifPolicy = MissingBuyerNifPolicy.REPORT
    extract_project_site: bool = False
