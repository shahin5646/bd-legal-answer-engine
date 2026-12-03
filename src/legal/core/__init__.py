"""Core utilities for BD Legal Answer Engine: config, security, ledger, boundaries, urls."""

from legal.core.boundaries import (
    FIXED_TEXT_ADVICE_REFUSAL,
    FIXED_TEXT_BANGLA_ONLY_EN_V1,
    FIXED_TEXT_NOT_IN_INDEX,
    FIXED_TEXT_REPEAL_TEMPLATE,
    FIXED_TEXT_STALENESS_TEMPLATE,
    check_query_boundary,
)
from legal.core.config import BudgetConfig, Settings, settings
from legal.core.ledger import (
    ModelFallbackError,
    ModelPrice,
    PriceNotConfiguredError,
    SpendLedger,
    SpendLimitError,
    verify_model_identity,
)
from legal.core.security import InputSanitizer, PIIDetector, fence_untrusted_text, security
from legal.core.urls import canonicalize_url, extract_domain, is_soft_404

__all__ = [
    "BudgetConfig",
    "Settings",
    "settings",
    "InputSanitizer",
    "PIIDetector",
    "fence_untrusted_text",
    "security",
    "SpendLedger",
    "ModelPrice",
    "PriceNotConfiguredError",
    "SpendLimitError",
    "ModelFallbackError",
    "verify_model_identity",
    "FIXED_TEXT_ADVICE_REFUSAL",
    "FIXED_TEXT_NOT_IN_INDEX",
    "FIXED_TEXT_BANGLA_ONLY_EN_V1",
    "FIXED_TEXT_REPEAL_TEMPLATE",
    "FIXED_TEXT_STALENESS_TEMPLATE",
    "check_query_boundary",
    "canonicalize_url",
    "extract_domain",
    "is_soft_404",
]
