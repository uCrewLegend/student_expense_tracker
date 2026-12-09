"""Currency Conversion module.

Design pattern: ADAPTER.
The rest of the system depends only on IRateProvider. The external rate API has
its own interface (USD-based quote table), and ExchangeRateAdapter converts it.
"""
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date

from currency.rate_cache import RateCache


@dataclass
class Rate:
    rate: float
    rate_date: str
    is_estimated: bool


class RateUnavailable(Exception):
    pass


class IRateProvider(ABC):
    """Port used by the Expense Ledger."""

    @abstractmethod
    def get_rate(self, from_currency, to_currency, on_date=None) -> Rate:
        ...


class ThirdPartyRateApi:
    """Stand-in for the external Exchange Rate Provider.

    It has its own, different interface: every rate is quoted against USD.
    Set RATE_PROVIDER_OFFLINE=1 to simulate an outage.
    """

    USD_QUOTES = {
        "USDAED": 3.6725, "USDEUR": 0.92, "USDGBP": 0.79,
        "USDINR": 83.2, "USDPKR": 278.5, "USDEGP": 48.6, "USDUSD": 1.0,
    }

    def fetch_latest(self):
        if os.environ.get("RATE_PROVIDER_OFFLINE") == "1":
            raise ConnectionError("Exchange rate provider is unavailable")
        return {"base": "USD", "date": date.today().isoformat(), "quotes": dict(self.USD_QUOTES)}


class ExchangeRateAdapter(IRateProvider):
    """Adapts ThirdPartyRateApi to IRateProvider, with fallback to the last stored rate."""

    def __init__(self, conn, api=None):
        self.api = api or ThirdPartyRateApi()
        self.cache = RateCache(conn)

    def get_rate(self, from_currency, to_currency, on_date=None) -> Rate:
        if from_currency == to_currency:
            return Rate(1.0, on_date or date.today().isoformat(), False)
        pair = f"{from_currency}/{to_currency}"
        try:
            payload = self.api.fetch_latest()
            quotes = payload["quotes"]
            usd_to_from = quotes[f"USD{from_currency}"]
            usd_to_to = quotes[f"USD{to_currency}"]
            rate = round(usd_to_to / usd_to_from, 6)
            self.cache.store(pair, rate, payload["date"])
            return Rate(rate, payload["date"], False)
        except KeyError:
            raise RateUnavailable(f"Currency pair {pair} is not supported")
        except ConnectionError:
            cached = self.cache.last_stored_rate(pair)
            if cached is None:
                raise RateUnavailable("No exchange rate is available right now")
            return Rate(cached["rate"], cached["rate_date"], True)
