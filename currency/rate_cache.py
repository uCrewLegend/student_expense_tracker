"""Stores the last known rate for each currency pair (fallback for UC-03, 3a-1)."""


class RateCache:
    def __init__(self, conn):
        self.conn = conn

    def store(self, currency_pair, rate, rate_date):
        self.conn.execute(
            "INSERT INTO rate_cache (currency_pair, rate, rate_date) VALUES (?, ?, ?) "
            "ON CONFLICT(currency_pair) DO UPDATE SET rate = excluded.rate, "
            "rate_date = excluded.rate_date",
            (currency_pair, rate, rate_date),
        )

    def last_stored_rate(self, currency_pair):
        return self.conn.execute(
            "SELECT rate, rate_date FROM rate_cache WHERE currency_pair = ?",
            (currency_pair,),
        ).fetchone()
