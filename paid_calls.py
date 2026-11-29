"""One open reservation per paid job, so a job is never sent twice: not by two workers, not after a crash.

A reservation is taken in its own IMMEDIATE transaction before the call. The caller closes it with outcome "ok" in the
same transaction that stores the result. A reservation left open (crash, ambiguous error) holds the job until someone
checks the provider's records. Only refusals the provider does not bill (429, 529, and 400 / 401 / 403) are closed as
"not_billed"; 429 and 529 are retried.
"""
import datetime
import sqlite3
import time
from typing import Callable, TypeVar

import anthropic

DUBAI = datetime.timezone(datetime.timedelta(hours=4))
NOT_BILLED_STATUSES = {400, 401, 403, 429, 529}
RETRIED_STATUSES = {429, 529}
MAX_RETRIES = 3

Result = TypeVar("Result")


def now() -> str:
    return datetime.datetime.now(DUBAI).isoformat()


def reserve(connection: sqlite3.Connection, stage: str, job_id: str, redo_after: str | None = None) -> bool:
    """redo_after: for an explicit --redo, the closed_at of the finished call the caller chose to replace. The reservation
    succeeds only if that exact call is still the latest, so two overlapping redo runs cannot both send."""
    if connection.in_transaction:
        connection.commit()
    connection.execute("BEGIN IMMEDIATE")
    try:
        existing = connection.execute("SELECT outcome, closed_at FROM paid_calls WHERE stage = ? AND job_id = ?", (stage, job_id)).fetchone()
        replaceable = existing is None or existing[0] == "not_billed" or (redo_after is not None and existing == ("ok", redo_after))
        if not replaceable:
            connection.rollback()
            return False
        connection.execute("INSERT OR REPLACE INTO paid_calls VALUES (?, ?, ?, NULL, NULL)", (stage, job_id, now()))
        connection.commit()
        return True
    except BaseException:
        connection.rollback()
        raise


def close(connection: sqlite3.Connection, stage: str, job_id: str, outcome: str) -> None:
    connection.execute("UPDATE paid_calls SET closed_at = ?, outcome = ? WHERE stage = ? AND job_id = ?", (now(), outcome, stage, job_id))


def send(connection: sqlite3.Connection, stage: str, job_id: str, call: Callable[[], Result], redo_after: str | None = None) -> Result | None:
    """Reserve, then call. Returns the response with the reservation still open, or None when the job is held."""
    for attempt in range(MAX_RETRIES + 1):
        if not reserve(connection, stage, job_id, redo_after):
            print(f"held  {stage}  {job_id}  (an earlier call is open or finished; check before re-sending)")
            return None
        try:
            return call()
        except anthropic.APIStatusError as error:
            if error.status_code not in NOT_BILLED_STATUSES:
                with connection:
                    close(connection, stage, job_id, "unknown")
                print(f"unknown  {stage}  {job_id}  http={error.status_code}  held")
                return None
            with connection:
                close(connection, stage, job_id, "not_billed")
            if error.status_code not in RETRIED_STATUSES or attempt == MAX_RETRIES:
                print(f"refused  {stage}  {job_id}  http={error.status_code}")
                return None
            time.sleep(min(60, 5 * 2 ** attempt))
        except anthropic.APIConnectionError:
            with connection:
                close(connection, stage, job_id, "unknown")
            print(f"unknown  {stage}  {job_id}  connection error after sending may have been billed; held")
            return None
    return None
