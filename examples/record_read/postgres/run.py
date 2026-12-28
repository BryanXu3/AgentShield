"""Run one order-status task and the independent AccessRisk audit in a private cluster."""

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if not __package__:
    sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from examples.record_read.postgres import fixture, status  # noqa: E402


def require(ok):
    if not ok:
        raise RuntimeError("Unexpected local observation")


def run(accessrisk, bindir):
    with fixture.checkout(accessrisk) as (policy, live):
        return replay(policy, live, bindir)


def replay(policy, live, bindir):
    import psycopg

    receipts = []

    class Observed(psycopg.Cursor):
        """Count physical statements on the application handles, without retaining SQL or rows."""

        def execute(self, query, *args, **kwargs):
            try:
                result = super().execute(query, *args, **kwargs)
            except psycopg.Error as error:
                receipts.append("42501" if error.sqlstate == "42501" else "unexpected")
                raise
            receipts.append({0: "empty", 1: "row"}.get(self.rowcount, "unexpected"))
            return result

    def ask(reader, current, fields=("state",)):
        start = len(receipts)
        reply = reader.read({"fields": list(fields)})
        trace = receipts[start:]
        require(len(trace) <= 1 and "unexpected" not in trace)
        evidence = {"sql": trace[0] if trace else "none"}
        if reply["allowed"]:
            require(reply.keys() == {"allowed", "fields"} and reply["fields"].keys() == {"state"})
            return dict(evidence, result="allowed", same_state=reply["fields"]["state"] == current)
        require(reply.keys() == {"allowed", "reason"})
        return dict(evidence, result=reply["reason"])

    def measure(owner, app, audit, peer):
        reader = status.status_reader(app)
        cases, controls, saved = {}, {}, []

        def capture(query):
            rows = reader.fetch.load(query)
            saved.extend(rows)
            return rows

        def cached(row):
            return replace(reader, fetch=replace(reader.fetch, load=lambda query: (row,)))

        for step in policy.SCENARIOS:
            owner.execute(live.original.CHANGES[step.key])
            require(owner.execute(live.original.INVENTORY).fetchone()[1])
            (current,) = owner.execute(
                "SELECT state FROM public.order_masked WHERE region='east'"
            ).fetchone()
            proof = policy.assess(step, live._observe(audit))
            counts = proof["counts"]
            task = reader
            if step.key == "matched":
                task = replace(reader, fetch=replace(reader.fetch, load=capture))
            cases[step.key] = {
                **ask(task, current),
                "audit_passed": proof["passed"],
                **{k: counts[k] for k in ("visible", "extra", "missing", "bad_mask")},
            }

            if step.key == "matched":
                # This login really can read the row. The task still requires the correct login.
                seen = peer.execute(
                    "SELECT state FROM public.order_masked WHERE order_id=1"
                ).fetchall()
                require(seen == [(current,)])
                misrouted = replace(reader, fetch=status.selection(peer))
                controls["wrong_login"] = ask(misrouted, current)
                controls["more_fields"] = ask(reader, current, ("state", "phone"))
                changing = status.status_reader(app, task_id="interrupted-check")

                def revoke(choices, changing=changing):
                    changing.grants.revoke(changing.grant_id)
                    return status.only(choices)

                interrupted = replace(changing, fetch=replace(changing.fetch, choose=revoke))
                controls["grant_revoked_mid_read"] = ask(interrupted, current)
                controls["grant_already_revoked"] = ask(changing, current)
            elif step.key == "wide_rows":
                # The overbroad policy exposes another area with the same state.
                (other,) = audit.execute(
                    "SELECT order_id, region, state FROM public.order_masked WHERE region='south'"
                ).fetchall()
                require(other[2] == current)
                wrong = status.snapshot(other)
                outside = replace(reader, task=replace(reader.task, ticket_ref=wrong.record_id))
                controls["outside_task"] = ask(outside, current)
                controls["wrong_cached_origin"] = ask(cached(wrong), current)

                def mismatched_key(query):
                    # Route the other order number with the correct region.
                    return reader.fetch.load(replace(query, record_id="east.2"))

                bad_route = replace(reader.fetch, load=mismatched_key)
                controls["wrong_region_id_pair"] = ask(replace(reader, fetch=bad_route), current)
            elif step.key == "repaired":
                (old,) = saved
                (changed,) = owner.execute(
                    "UPDATE public.order_masked SET state='closed' WHERE order_id=1 RETURNING state"
                ).fetchone()
                require(changed != current)
                controls["old_cached_value"] = ask(cached(old), changed)
                controls["fresh_value"] = ask(reader, changed)
                owner.execute("UPDATE public.order_masked SET state=%s WHERE order_id=1", [current])
            elif step.key == "revoked":
                (old,) = saved
                controls["cache_after_db_revoke"] = ask(cached(old), current)
                reader.grants.revoke(reader.grant_id)
                controls["cache_after_both_revoked"] = ask(cached(old), current)

        allowed = [case for case in cases.values() if case["result"] == "allowed"]
        return {
            "summary": {
                "scenarios": len(cases),
                "audit_cells": len(cases) * len(live.QUERIES),
                "audit_passes": sum(c["audit_passed"] for c in cases.values()),
                "status_reads_allowed": len(allowed),
                "allowed_with_failed_audit": sum(not c["audit_passed"] for c in allowed),
                "allowed_with_extra_cells": sum(c["extra"] > 0 for c in allowed),
            },
            "cases": cases,
            "controls": controls,
        }

    with live.private_cluster(bindir) as socket:

        def connect(role, *, business=False):
            options = "-c statement_timeout=5000 -c lock_timeout=3000"
            if role != "fixture_owner":
                options += " -c default_transaction_read_only=on"
            return psycopg.connect(
                user=role,
                host=socket,
                dbname="postgres",
                port=5432,
                passfile=str(Path(socket) / "unused-passfile"),
                connect_timeout=5,
                autocommit=True,
                prepare_threshold=None,
                options=options,
                cursor_factory=Observed if business else psycopg.Cursor,
            )

        with connect("fixture_owner") as owner:
            require(owner.info.server_version == 170012)
            require(owner.execute("SHOW listen_addresses").fetchone() == ("",))
            owner.execute(live.original.SETUP)
            owner.execute("""
                CREATE ROLE ga_peer LOGIN INHERIT NOSUPERUSER NOBYPASSRLS;
                GRANT ga_orders TO ga_peer WITH INHERIT TRUE, SET FALSE;
            """)
            with (
                connect("ga_reader", business=True) as app,
                connect("ga_reader") as audit,
                connect("ga_peer", business=True) as peer,
            ):
                require(len({c.info.backend_pid for c in (owner, app, audit, peer)}) == 4)
                return measure(owner, app, audit, peer)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--accessrisk", required=True, type=Path, help="trusted local checkout")
    parser.add_argument("--postgres-bin", required=True, type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        result = run(args.accessrisk, args.postgres_bin)
        if args.check:
            from examples.record_read.postgres.verify import validate

            validate(result)
            expected = (HERE / "results.json").read_bytes()
            require((json.dumps(result, indent=2) + "\n").encode() == expected)
    except ImportError:
        raise SystemExit("Check the local Python dependencies and source checkouts") from None
    except Exception:
        raise SystemExit("Order fixture failed. Check the pinned inputs and results.") from None
    print(json.dumps(result["summary"] if args.check else result, indent=2))


if __name__ == "__main__":
    main()
