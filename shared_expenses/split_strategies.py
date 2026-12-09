"""How a shared expense is divided among members (UC-14).

Design pattern: STRATEGY.
Each split method is its own class with the same split() interface. GroupService
picks a strategy by name and never branches on the split method itself.
"""
from abc import ABC, abstractmethod


class SplitError(Exception):
    pass


class SplitStrategy(ABC):
    @abstractmethod
    def split(self, total, member_ids, payer_id, custom_shares=None) -> dict:
        """Return {member_id: share_amount}. Shares always sum to `total`."""


class EqualSplit(SplitStrategy):
    def split(self, total, member_ids, payer_id, custom_shares=None):
        cents = round(total * 100)
        base, remainder = divmod(cents, len(member_ids))
        shares = {m: base for m in member_ids}
        # Business rule 5: rounding differences go to the payer.
        receiver = payer_id if payer_id in shares else member_ids[0]
        shares[receiver] += remainder
        return {m: c / 100 for m, c in shares.items()}


class CustomSplit(SplitStrategy):
    def split(self, total, member_ids, payer_id, custom_shares=None):
        custom_shares = custom_shares or {}
        shares = {}
        for m in member_ids:
            value = custom_shares.get(m, 0)
            if value < 0:
                raise SplitError("Shares cannot be negative.")
            shares[m] = round(value, 2)
        difference = round(total - sum(shares.values()), 2)
        if abs(difference) >= 0.01:
            raise SplitError(f"The shares do not add up to the total. Difference: {difference:+.2f}.")
        return shares


SPLIT_STRATEGIES = {"equal": EqualSplit, "custom": CustomSplit}


def get_split_strategy(method) -> SplitStrategy:
    try:
        return SPLIT_STRATEGIES[method]()
    except KeyError:
        raise SplitError("Choose equal or custom split.")
