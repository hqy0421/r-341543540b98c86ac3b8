"""Joint opening batch publication.

The implementation lives in :mod:`review.batch` because confirmation combines
plan/gate evaluation with the shelf transaction. This module is the
release-layer entry point used by callers that think of the operation as a
batch publication.
"""
from review.batch import (
    confirm_batch,
    describe_batch,
    normalize_confirmation,
    open_both_entries,
    opening_preview,
    prepare_batch,
    publish_batch,
    confirm_opening,
)

__all__ = [
    "confirm_batch",
    "describe_batch",
    "normalize_confirmation",
    "open_both_entries",
    "opening_preview",
    "prepare_batch",
    "publish_batch",
    "confirm_opening",
]
