"""Persistent JSONL spend ledger and model identity verification."""

from __future__ import annotations

import datetime
import json
from dataclasses import dataclass
from pathlib import Path


class PriceNotConfiguredError(RuntimeError):
    """Raised when a paid call is attempted without owner-supplied model pricing."""


class SpendLimitError(RuntimeError):
    """Raised when a call would breach the daily spend cap or balance floor."""


class ModelFallbackError(RuntimeError):
    """Raised when a provider returns a different model than requested."""


@dataclass(frozen=True)
class ModelPrice:
    """Owner-supplied USD price per 1M tokens."""

    input_per_1m: float
    output_per_1m: float = 0.0


def verify_model_identity(expected_model: str, returned_model: str) -> None:
    """Raise ``ModelFallbackError`` if ``returned_model`` does not match ``expected_model``."""
    if not expected_model or not returned_model:
        return
    exp_clean = expected_model.split("/")[-1].split(":")[0].lower()
    ret_lower = returned_model.lower()
    if expected_model.lower() not in ret_lower and exp_clean not in ret_lower:
        raise ModelFallbackError(
            f"Model swap detected: requested '{expected_model}', got '{returned_model}'."
        )


class SpendLedger:
    """Append-only JSONL spend ledger enforcing daily cap and balance floor."""

    def __init__(
        self,
        ledger_path: Path,
        *,
        prices: dict[str, ModelPrice] | None = None,
        daily_cap_usd: float = 0.05,
        balance_floor_usd: float = 0.30,
        available_balance_usd: float | None = None,
    ) -> None:
        self.ledger_path = ledger_path
        self.prices = dict(prices or {})
        self.daily_cap_usd = daily_cap_usd
        self.balance_floor_usd = balance_floor_usd
        self.available_balance_usd = available_balance_usd

    def require_price(self, model: str) -> ModelPrice:
        """Return configured price for ``model`` or fail fast."""
        if model not in self.prices:
            raise PriceNotConfiguredError(
                f"No owner-supplied price configured for model '{model}'; refusing paid call."
            )
        return self.prices[model]

    def today_spend_usd(self, *, today: str | None = None) -> float:
        """Sum recorded USD spend for ``today`` (UTC YYYY-MM-DD)."""
        if not self.ledger_path.exists():
            return 0.0
        target_day = today or datetime.datetime.now(datetime.UTC).date().isoformat()
        total = 0.0
        with self.ledger_path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                if row.get("date") == target_day:
                    total += float(row.get("cost_usd", 0.0))
        return total

    def check_budget(self, model: str, estimated_cost_usd: float = 0.0) -> None:
        """Refuse call if price is missing, daily cap is reached, or balance < floor."""
        self.require_price(model)
        if (
            self.available_balance_usd is not None
            and self.available_balance_usd - estimated_cost_usd < self.balance_floor_usd
        ):
            raise SpendLimitError("Available balance would drop below SPEND_FLOOR_USD.")
        if self.today_spend_usd() + estimated_cost_usd > self.daily_cap_usd:
            raise SpendLimitError("Call would exceed DAILY_SPEND_CAP_USD.")

    def record(
        self,
        *,
        model: str,
        purpose: str,
        input_tokens: int,
        output_tokens: int = 0,
    ) -> float:
        """Compute cost from owner-supplied price, enforce caps, and append to ledger."""
        price = self.require_price(model)
        cost_usd = (
            input_tokens * price.input_per_1m / 1_000_000
            + output_tokens * price.output_per_1m / 1_000_000
        )
        self.check_budget(model, estimated_cost_usd=cost_usd)

        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        now = datetime.datetime.now(datetime.UTC)
        entry = {
            "ts": now.isoformat(),
            "date": now.date().isoformat(),
            "model": model,
            "purpose": purpose,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": round(cost_usd, 8),
        }
        with self.ledger_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        return cost_usd

    def record_zero_cost(self, *, model: str, purpose: str) -> float:
        """Append a $0.00 accounting entry (e.g. cache hit) without requiring a price."""
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        now = datetime.datetime.now(datetime.UTC)
        entry = {
            "ts": now.isoformat(),
            "date": now.date().isoformat(),
            "model": model,
            "purpose": purpose,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
        }
        with self.ledger_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        return 0.0
