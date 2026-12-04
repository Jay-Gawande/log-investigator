"""Evaluation scenarios with ground truth.

truth            -> the (service, error_type) that is the real root cause the user is asking about
expected_window  -> minutes after midnight of the incident the user is asking about; a run has the
                    right window if the investigated period overlaps it
"""
from dataclasses import dataclass
from datetime import datetime, timedelta

from .scenario_data import DECOY_KIND, IncidentSpec

DAY = datetime(2026, 10, 1)
RANGE_START = DAY
RANGE_END = datetime(2026, 10, 1, 23, 59, 59)

DEFAULT_DESCRIPTION = "Users reported failures around 2 PM"


def _m(hour, minute=0):
    return hour * 60 + minute


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    incidents: tuple
    truth: tuple                 # (service, error_type)
    expected_window: tuple       # (start_min, end_min)
    noise_p: float = 0.0
    note: str = ""
    search_range: tuple = None   # (start_min, end_min) the user searches; None = the whole day

    def search(self):
        if not self.search_range:
            return RANGE_START, RANGE_END
        a, b = self.search_range
        return DAY + timedelta(minutes=a), DAY + timedelta(minutes=b)

    def window(self):
        a, b = self.expected_window
        return DAY + timedelta(minutes=a), DAY + timedelta(minutes=b)


_ALL = [
    # ---- the three easy kinds (the current pipeline already solves these) ----
    Scenario(
        "db_failure", DEFAULT_DESCRIPTION,
        (IncidentSpec("db_failure", _m(14, 5), 12),),
        ("db-service", "DB_CONNECTION_FAILED"), (_m(14, 5), _m(14, 17)),
        note="easy: database connection failures cascade to order-service and api-gateway",
    ),
    Scenario(
        "auth_failure", DEFAULT_DESCRIPTION,
        (IncidentSpec("auth_failure", _m(14, 5), 12),),
        ("auth-service", "AUTH_FAILED"), (_m(14, 5), _m(14, 17)),
        note="easy: auth failures cascade to api-gateway",
    ),
    Scenario(
        "high_latency", DEFAULT_DESCRIPTION,
        (IncidentSpec("high_latency", _m(14, 5), 12),),
        ("db-service", "SLOW_QUERY"), (_m(14, 5), _m(14, 17)),
        note="easy: slow queries, WARN only",
    ),
    # ---- harder scenarios built to find weaknesses ----
    Scenario(
        "red_herring", DEFAULT_DESCRIPTION,
        (IncidentSpec("db_failure", _m(14, 5), 12),
         IncidentSpec(DECOY_KIND, _m(13, 58), 10)),
        ("db-service", "DB_CONNECTION_FAILED"), (_m(14, 5), _m(14, 17)),
        note="an unrelated BAD_PASSWORD warning burst starts 7 minutes before the real failure and overlaps it",
    ),
    Scenario(
        "two_incidents", "Users could not log in around 9 AM",
        (IncidentSpec("db_failure", _m(14, 5), 12),
         IncidentSpec("auth_failure", _m(9, 0), 6)),
        ("auth-service", "AUTH_FAILED"), (_m(9, 0), _m(9, 6)),
        note="a bigger database incident at 14:05 and a smaller login incident at 09:00; the user asks about login",
    ),
    Scenario(
        "noisy_baseline", DEFAULT_DESCRIPTION,
        (IncidentSpec("db_failure", _m(14, 5), 12),),
        ("db-service", "DB_CONNECTION_FAILED"), (_m(14, 5), _m(14, 17)),
        noise_p=0.15,
        note="db_failure with a high background rate of BAD_PASSWORD warnings",
    ),
    Scenario(
        "two_incidents_scoped", "Users could not log in around 9 AM",
        (IncidentSpec("db_failure", _m(14, 5), 12),
         IncidentSpec("auth_failure", _m(9, 0), 6)),
        ("auth-service", "AUTH_FAILED"), (_m(9, 0), _m(9, 6)),
        search_range=(_m(8, 0), _m(10, 0)),
        note="same data as two_incidents, but the user narrows the search to 08:00-10:00",
    ),
]

SCENARIOS = {s.name: s for s in _ALL}
