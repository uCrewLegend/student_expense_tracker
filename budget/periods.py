"""Budget period calculation.

Design pattern: STRATEGY.
Each period type works out its start and end dates in its own way. The budget
code asks the strategy for the period and never branches on the period type.
A new period type is a new class registered in PERIOD_STRATEGIES.
"""
import calendar
from abc import ABC, abstractmethod
from datetime import date, timedelta


class PeriodStrategy(ABC):
    repeats = True

    @abstractmethod
    def period_containing(self, day: date):
        """Return (start, end) of the period that contains `day`."""

    def next_period(self, previous_end: date):
        return self.period_containing(previous_end + timedelta(days=1))


class WeeklyPeriod(PeriodStrategy):
    def period_containing(self, day):
        start = day - timedelta(days=day.weekday())          # Monday
        return start, start + timedelta(days=6)              # Sunday


class MonthlyPeriod(PeriodStrategy):
    def period_containing(self, day):
        last = calendar.monthrange(day.year, day.month)[1]
        return day.replace(day=1), day.replace(day=last)


class SemesterPeriod(PeriodStrategy):
    """Spring: Jan-May, Summer: Jun-Aug, Fall: Sep-Dec."""

    SEMESTERS = ((1, 5), (6, 8), (9, 12))

    def period_containing(self, day):
        for first, last in self.SEMESTERS:
            if first <= day.month <= last:
                end_day = calendar.monthrange(day.year, last)[1]
                return date(day.year, first, 1), date(day.year, last, end_day)
        raise ValueError("Month out of range")


class CustomPeriod(PeriodStrategy):
    repeats = False

    def __init__(self, start: date, end: date):
        if end < start:
            raise ValueError("End date must be on or after the start date.")
        self.start, self.end = start, end

    def period_containing(self, day):
        return self.start, self.end

    def next_period(self, previous_end):
        return None


PERIOD_STRATEGIES = {
    "weekly": WeeklyPeriod,
    "monthly": MonthlyPeriod,
    "semester": SemesterPeriod,
}


def get_period_strategy(period_type, start=None, end=None) -> PeriodStrategy:
    if period_type == "custom":
        if start is None or end is None:
            raise ValueError("A custom budget needs a start date and an end date.")
        return CustomPeriod(start, end)
    try:
        return PERIOD_STRATEGIES[period_type]()
    except KeyError:
        raise ValueError(f"Unknown period type: {period_type}")
