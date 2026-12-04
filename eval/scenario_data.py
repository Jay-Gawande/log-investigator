"""Synthetic data with several incidents, decoys and background noise, for the evaluation.

Reuses the building blocks of app.generator (normal_request, incident_request, ms, flush)
without modifying that module. Seed with random.seed(...) and Faker.seed(...) before calling.
"""
import random
from dataclasses import dataclass
from datetime import timedelta

from faker import Faker

from app.generator import flush, incident_request, ms, normal_request

fake = Faker()

REAL_KINDS = {"db_failure", "auth_failure", "high_latency"}
DECOY_KIND = "decoy_bad_password"


@dataclass(frozen=True)
class IncidentSpec:
    kind: str            # db_failure | auth_failure | high_latency | decoy_bad_password
    start_min: int       # minutes after midnight
    len_min: int
    p: float = 0.6       # probability that a request inside the window is affected


def _bad_password_line(t, request_id):
    return (ms(t, 30), "auth-service", "WARN", request_id,
            f"Invalid password attempt for user {fake.user_name()}", "BAD_PASSWORD", 20)


def _request_id(rows):
    return rows[0][3]    # columns: ts, service, level, request_id, message, error_type, latency_ms


def decoy_request(t):
    """A healthy request that also logs a BAD_PASSWORD warning: noisy, but not the cause of anything."""
    rows = normal_request(t)
    rows.append(_bad_password_line(t, _request_id(rows)))
    return rows


def noisy_normal_request(t, noise_p):
    rows = normal_request(t)
    if random.random() < noise_p:
        rows.append(_bad_password_line(t, _request_id(rows)))
    return rows


def _rows_for(kind, t):
    if kind == DECOY_KIND:
        return decoy_request(t)
    if kind in REAL_KINDS:
        return incident_request(t, kind)
    raise ValueError(f"unknown incident kind: {kind}")


def generate_scenario(n_requests, day_start, incidents, noise_p=0.0, batch_size=50000):
    """Insert n_requests requests for one day. Incidents are checked in order, so when windows overlap
    the earlier spec in the list wins for a request that qualifies for both."""
    windows = [
        (day_start + timedelta(minutes=i.start_min),
         day_start + timedelta(minutes=i.start_min + i.len_min), i)
        for i in incidents
    ]
    buffer = []
    for _ in range(n_requests):
        t = day_start + timedelta(seconds=random.uniform(0, 86400))
        rows = None
        for start, end, spec in windows:
            if start <= t < end and random.random() < spec.p:
                rows = _rows_for(spec.kind, t)
                break
        if rows is None:
            rows = noisy_normal_request(t, noise_p) if noise_p else normal_request(t)
        buffer.extend(rows)
        if len(buffer) >= batch_size:
            flush(buffer)
            buffer = []
    if buffer:
        flush(buffer)
