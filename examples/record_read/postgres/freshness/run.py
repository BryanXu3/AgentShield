"""Recheck one cached status on a new private PostgreSQL 17.12 cluster."""

import argparse
import json
import subprocess
import sys
from contextlib import ExitStack, nullcontext
from dataclasses import replace
from pathlib import Path

import psycopg

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
if not __package__:
    sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
MODES = ("cache", "repeatable", "fresh")
CASES = (
    "unchanged",
    "updated_before",
    "value_restored",
    "wrong_order",
    "database_revoked",
    "row_filtered",
    "application_revoked",
    "statement_timeout",
    "reader_missing",
    "updated_during",
    "database_revoked_during",
    "application_revoked_during",
)
TARGET = (
    "SELECT order_id, region, state FROM public.order_masked WHERE order_id=1 AND region='east'"
)
UPDATE = "UPDATE public.order_masked SET state=%s WHERE order_id=1 RETURNING state"


def require(ok):
    if not ok:
        raise RuntimeError("Unexpected local evidence")


def observe(owner, audit, reader, hit):
    """An owner value and a different session's effective access, independent of the task."""
    (row,) = owner.execute(TARGET).fetchall()
    try:
        visible = audit.execute(TARGET).fetchall()
    except psycopg.errors.InsufficientPrivilege as exc:
        require(exc.sqlstate == "42501")
        db = "42501"
    else:
        require(visible in ([], [row]))
        db = "row" if visible else "empty"
    return row[2], {
        "db": db,
        "grant": reader.grants.status(reader.grant_id),
        "same_origin": (
            (hit.source, hit.tenant_id, hit.record_id)
            == (reader.source, reader.task.tenant_id, f"{row[1]}.{row[0]}")
        ),
        "same_value": hit.fields["state"] == row[2],
    }


def warm(reader):
    """Capture the actual selected row of one successful earlier PEP call."""
    seen = []

    def load(query):
        rows = reader.fetch.load(query)
        seen.extend(rows)
        return rows

    initial = replace(reader, fetch=replace(reader.fetch, load=load))
    reply = initial.read({"fields": ["state"]})
    (hit,) = seen
    require(reply == {"allowed": True, "fields": hit.fields})
    return hit


def compare(method, reader, hit, db):
    from examples.record_read.postgres import status
    from examples.record_read.postgres.freshness.refresh import check_origin, refreshed

    if method == "fresh":
        return refreshed(reader, hit, db)

    def load(query):
        if method == "cache":
            return (hit,)
        # Negative control. Reuse the old snapshot, including the trusted origin check.
        check_origin(hit, query)
        return status.selection(db).load(query)

    return replace(reader, fetch=replace(reader.fetch, load=load))


def summarize(cases, method):
    counts = {
        "queries": 0,
        "stale": 0,
        "unauthorized": 0,
        "valid_denials": 0,
        "changed_value_at_release": 0,
        "lost_authority_at_release": 0,
    }
    for case in cases.values():
        before, reply = case["before"], case[method]
        allowed = reply["result"] == "allowed"
        counts["queries"] += reply["sql"] != "none"
        if "after" in case:
            after = case["after"]
            counts["changed_value_at_release"] += allowed and not reply["same_end"]
            counts["lost_authority_at_release"] += allowed and (
                after["db"] != "row" or after["grant"] != "active"
            )
            continue
        eligible = before["same_origin"] and before["grant"] == "active" and before["db"] == "row"
        counts["stale"] += allowed and not reply["same_start"]
        counts["unauthorized"] += allowed and not eligible
        counts["valid_denials"] += not allowed and eligible
    return counts


def replay(live, socket):
    from examples.record_read.postgres import status

    # Count every application handle, including the one that warmed the cache.
    trace = []

    class Measured(psycopg.Cursor):
        def execute(self, query, params=None, **kwargs):
            before = self.connection.info.transaction_status.name
            result = "unexpected"
            try:
                cursor = super().execute(query, params, **kwargs)
            except psycopg.Error as exc:
                result = exc.sqlstate
                if result == "57014" and "statement timeout" not in (
                    exc.diag.message_primary or ""
                ):
                    result = "unexpected"
                raise
            else:
                result = {0: "empty", 1: "row"}.get(self.rowcount, "unexpected")
                return cursor
            finally:
                bound = query == status.QUERY and params == ("east", 1)
                trace.append((self.connection, before, bound, result))

    with ExitStack() as stack:

        def connect(*, task=False, admin=False):
            options = "-c lock_timeout=3000 -c statement_timeout=" + ("300" if task else "5000")
            if not admin:
                options += " -c default_transaction_read_only=on"
            return stack.enter_context(
                psycopg.connect(
                    host=socket,
                    dbname="postgres",
                    user="fixture_owner" if admin else "ga_reader",
                    port=5432,
                    passfile=str(Path(socket) / "unused-passfile"),
                    autocommit=True,
                    prepare_threshold=None,
                    connect_timeout=5,
                    options=options,
                    cursor_factory=Measured if task else psycopg.Cursor,
                )
            )

        owner = connect(admin=True)
        require(owner.info.server_version == 170012)
        require(owner.execute("SHOW listen_addresses").fetchone() == ("",))
        owner.execute(live.original.SETUP)
        owner.execute(live.original.CHANGES["matched"])
        audit, seed = connect(), connect(task=True)
        rr, fresh, missing = (connect(task=True) for _ in range(3))
        require(len({c.info.backend_pid for c in (owner, audit, seed, rr, fresh, missing)}) == 6)
        missing.close()
        for db in (audit, seed, rr, fresh):
            require(
                db.execute(
                    "SELECT session_user=current_user AND current_user='ga_reader', "
                    "current_setting('transaction_read_only'), "
                    "current_setting('transaction_isolation')"
                ).fetchone()
                == (True, "on", "read committed")
            )

        def run_one(key, method):
            transaction = method == "repeatable"
            db = rr if transaction else fresh
            initial = seed
            if transaction:
                rr.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
                if key in ("row_filtered", "statement_timeout"):
                    # Pin without holding a table lock that would block the test setup.
                    rr.execute("SELECT pg_current_snapshot()").fetchone()
                else:
                    initial = rr
            reader = status.status_reader(initial)
            trace.clear()
            hit = warm(reader)
            require(len(trace) == 1 and trace[0][0] is initial and trace[0][2:] == (True, "row"))
            original = hit.fields["state"]
            if transaction:
                require(rr.execute("SHOW transaction_isolation").fetchone() == ("repeatable read",))
            if key == "wrong_order":
                (other,) = owner.execute(
                    "SELECT order_id, region, state FROM public.order_masked WHERE region='south'"
                ).fetchall()
                hit = status.snapshot(other)
            if key == "reader_missing":
                db = missing

            def change():
                if key.startswith("updated_") or key == "value_restored":
                    require(owner.execute(UPDATE, ("closed",)).fetchone()[0] != original)
                    if key == "value_restored":
                        require(owner.execute(UPDATE, (original,)).fetchone() == (original,))
                elif key.startswith("database_revoked"):
                    owner.execute(live.original.CHANGES["revoked"])
                elif key.startswith("application_revoked"):
                    reader.grants.revoke(reader.grant_id)
                elif key == "row_filtered":
                    owner.execute("DROP POLICY east_orders ON public.order_masked")

            if not key.endswith("_during"):
                change()
            if transaction and key == "updated_before":
                # The actual adapter refuses the old snapshot before any fallback query.
                trace.clear()
                guarded = compare("fresh", reader, hit, rr).read({"fields": ["state"]})
                require(guarded == {"allowed": False, "reason": "source_unavailable"} and not trace)
                require(rr.info.transaction_status.name == "INTRANS")
            task = compare(method, reader, hit, db)

            def choose(choices):
                selected = task.fetch.choose(choices)
                if key.endswith("_during"):
                    change()
                return selected

            instrumented = replace(task, fetch=replace(task.fetch, choose=choose))
            start, before = observe(owner, audit, reader, hit)
            with owner.transaction() if key == "statement_timeout" else nullcontext():
                if key == "statement_timeout":
                    owner.execute("LOCK TABLE public.order_masked IN ACCESS EXCLUSIVE MODE")
                trace.clear()
                reply = instrumented.read({"fields": ["state"]})
                sql = "none"
                if trace:
                    ((handle, prior, bound, sql),) = trace
                    require(handle is db and bound and sql in ("row", "empty", "42501", "57014"))
                    require(prior == ("INTRANS" if transaction else "IDLE"))
            require(fresh.info.transaction_status.name == "IDLE")
            end, after = observe(owner, audit, reader, hit)
            facts = {"before": before}
            if before != after:
                facts["after"] = after
            result = {"sql": sql}
            if reply["allowed"]:
                require(
                    reply.keys() == {"allowed", "fields"} and reply["fields"].keys() == {"state"}
                )
                value = reply["fields"]["state"]
                result.update(result="allowed", same_start=value == start)
                if before != after:
                    result["same_end"] = value == end
            else:
                require(reply.keys() == {"allowed", "reason"})
                result["result"] = reply["reason"]
            if transaction:
                rr.execute("ROLLBACK")
            if key.startswith("updated_"):
                owner.execute(UPDATE, (original,))
            elif key.startswith("database_revoked"):
                owner.execute(live.original.JOIN_ORDERS)
            elif key == "row_filtered":
                owner.execute(live.original.EAST)
            return facts, result

        cases = {}
        for key in CASES:
            outputs = {}
            for method in MODES:
                facts, outputs[method] = run_one(key, method)
                if key in cases:
                    require(facts == cases[key])
                cases[key] = facts
            cases[key].update(outputs)
        return {
            "summary": {method: summarize(cases, method) for method in MODES},
            "cases": cases,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--accessrisk", type=Path, required=True)
    parser.add_argument("--postgres-bin", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    from examples.record_read.postgres import fixture

    with (
        fixture.checkout(args.accessrisk) as (_, live),
        live.private_cluster(args.postgres_bin) as socket,
    ):
        result = replay(live, socket)
    if args.check:
        from examples.record_read.postgres.freshness.verify import validate

        validate(result)
        require(
            (json.dumps(result, indent=2) + "\n").encode() == (HERE / "results.json").read_bytes()
        )
    print(json.dumps(result["summary"] if args.check else result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        ImportError,
        RuntimeError,
        ValueError,
        subprocess.SubprocessError,
        psycopg.Error,
    ):
        raise SystemExit(
            "Order refresh replay failed. Check the trusted local inputs and evidence."
        ) from None
