"""Host-side handling of a cached candidate for the fixed order-status task."""

from dataclasses import replace

from examples.record_read.postgres import status


def check_origin(hit, query):
    """Quarantine a misrouted cache entry, even if its value happens to match."""
    if type(hit) is not status.SourceRecord or (
        hit.source,
        hit.tenant_id,
        hit.record_id,
    ) != (query.source, query.tenant_id, query.record_id):
        raise LookupError("Unbound order candidate")


def refreshed(reader, hit, db):
    """Keep the existing PEP and grant. Supply an exclusive read-only autocommit connection."""
    live = status.selection(db)

    def load(query):
        check_origin(hit, query)
        if db.autocommit is not True or db.info.transaction_status.name != "IDLE":
            raise LookupError("Expected an idle reader")
        # Rebuild the candidate from the authorized database row, including its actual origin.
        return live.load(query)

    return replace(reader, fetch=replace(reader.fetch, load=load))
