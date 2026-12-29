"""Trusted host for a single fixed order. Only the status PEP sees a tool request."""

from dataclasses import replace

from examples.record_read.postgres import status

# The real task query, restricted by the reader's database role and row policy.
# The private versions and projected value come from one statement snapshot.
TAGGED = f"""
    SELECT q.order_id, q.region, q.state, h.revision, h.epoch
    FROM ({status.QUERY}) q JOIN public.handoff_head h USING (order_id, region)
    WHERE h.reader = session_user AND h.active
"""
LOCK = """
    SELECT revision, epoch, active FROM public.handoff_head
    WHERE order_id = 1 AND region = 'east' AND reader = 'ga_reader'
    FOR UPDATE NOWAIT
"""
CURRENT = "SELECT state FROM ONLY public.order_masked WHERE order_id = 1 AND region = 'east'"
INSERT = "INSERT INTO public.handoff_queue (order_id, region, state) VALUES (1, 'east', %s)"


def capture(reader, db):
    """Retain the origin and private versions only after one successful, bound PEP call."""
    samples = []

    def load(query):
        area, number = query.record_id.split(".")
        (row,) = db.execute(TAGGED, (area, int(number))).fetchall()
        hit = status.snapshot(row[:3])
        samples.append((hit, row[3:]))
        return (hit,)

    task = replace(reader, fetch=replace(reader.fetch, load=load))
    reply = task.read({"fields": ["state"]})
    if not reply["allowed"]:
        raise ValueError("Initial read failed")
    ((hit, versions),) = samples
    if (
        (hit.source, hit.tenant_id, hit.record_id) != (status.ASSET, status.SHOP, "east.1")
        or reply != {"allowed": True, "fields": hit.fields}
        or hit.fields.keys() != {"state"}
    ):
        raise ValueError("Unbound initial read")
    return hit, versions


def admit(db, method, value, versions, *, before_insert=None):
    """An isolated queue transaction. Errors propagate without a fallback insert."""
    if db.autocommit is not True or db.info.transaction_status.name != "IDLE":
        raise ValueError("Expected an idle queue writer")
    if method not in {"direct", "refresh", "current", "versioned"}:
        raise ValueError("Unknown method")
    with db.transaction():
        if method in {"current", "versioned"}:
            ((revision, epoch, active),) = db.execute(LOCK).fetchall()
            ((state,),) = db.execute(CURRENT).fetchall()
            if not active or state != value:
                return "withheld"
            if method == "versioned" and (revision, epoch) != versions:
                return "withheld"
            if before_insert is not None:
                before_insert()
        if db.execute(INSERT, (value,)).rowcount != 1:
            raise RuntimeError("Unexpected insert count")
    return "queued"
