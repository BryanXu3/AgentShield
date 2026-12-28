"""Required columns when opening an enrolled delivery without installing its schema."""

from __future__ import annotations

import sqlite3

QUEUE = {
    "deliveries": (
        "key,item_id,ticket,recipient,body,state,attempts,receipt,error,owner,lease,guard_operation"
    ),
    "sender_bindings": "key,tenant,grant_id,version,issuance,proof_id,reason,observed_version",
}
_ID = "tenant,grant_id,version,issuance"
_MESSAGE = "message_key,item_id,ticket,recipient,body"
RECIPIENT = {
    "guard_authority": f"{_ID},active,{_MESSAGE}",
    "guard_inbox": f"{_ID},{_MESSAGE}",
    "guard_receipts": "tenant,message_key,receipt,binding",
    "closure_enrollment": "tenant,grant_id,version,operation",
    "closure_acceptance": "operation,receipt",
    "closure_proofs": "operation,proof_id,seen_version,seen_issuance,seen_active,checksum",
}


def installed(db: sqlite3.Connection, tables: dict[str, str]) -> bool:
    """Check compatibility only. The message and its evidence still require verification."""
    objects = {(kind, name) for kind, name in db.execute("SELECT type, name FROM sqlite_master")}
    if "closure_enrollment" in tables and ("trigger", "closure_record_receipt") not in objects:
        return False
    for name, fields in tables.items():
        if ("table", name) not in objects:
            return False
        # Only the fixed definitions above supply table names.
        actual = {row[1] for row in db.execute(f"PRAGMA table_info({name})")}
        if not set(fields.split(",")) <= actual:
            return False
    return True
