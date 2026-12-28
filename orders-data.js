window.ORDER_READS = {
  "summary": {
    "scenarios": 10,
    "audit_cells": 280,
    "audit_passes": 3,
    "status_reads_allowed": 7,
    "allowed_with_failed_audit": 5,
    "allowed_with_extra_cells": 3
  },
  "cases": {
    "matched": {
      "sql": "row",
      "result": "allowed",
      "same_state": true,
      "audit_passed": true,
      "visible": 6,
      "extra": 0,
      "missing": 0,
      "bad_mask": 0
    },
    "missing_column": {
      "sql": "row",
      "result": "allowed",
      "same_state": true,
      "audit_passed": false,
      "visible": 5,
      "extra": 0,
      "missing": 1,
      "bad_mask": 0
    },
    "wide_rows": {
      "sql": "row",
      "result": "allowed",
      "same_state": true,
      "audit_passed": false,
      "visible": 24,
      "extra": 18,
      "missing": 0,
      "bad_mask": 0
    },
    "table_grant": {
      "sql": "row",
      "result": "allowed",
      "same_state": true,
      "audit_passed": false,
      "visible": 7,
      "extra": 1,
      "missing": 0,
      "bad_mask": 0
    },
    "inherited": {
      "sql": "row",
      "result": "allowed",
      "same_state": true,
      "audit_passed": false,
      "visible": 14,
      "extra": 8,
      "missing": 0,
      "bad_mask": 0
    },
    "residual": {
      "sql": "42501",
      "result": "source_unavailable",
      "audit_passed": false,
      "visible": 6,
      "extra": 6,
      "missing": 0,
      "bad_mask": 0
    },
    "no_policy": {
      "sql": "empty",
      "result": "source_unavailable",
      "audit_passed": false,
      "visible": 0,
      "extra": 0,
      "missing": 6,
      "bad_mask": 0
    },
    "bad_mask": {
      "sql": "row",
      "result": "allowed",
      "same_state": true,
      "audit_passed": false,
      "visible": 6,
      "extra": 0,
      "missing": 0,
      "bad_mask": 1
    },
    "repaired": {
      "sql": "row",
      "result": "allowed",
      "same_state": true,
      "audit_passed": true,
      "visible": 6,
      "extra": 0,
      "missing": 0,
      "bad_mask": 0
    },
    "revoked": {
      "sql": "42501",
      "result": "source_unavailable",
      "audit_passed": true,
      "visible": 0,
      "extra": 0,
      "missing": 0,
      "bad_mask": 0
    }
  },
  "controls": {
    "wrong_login": {
      "sql": "empty",
      "result": "source_unavailable"
    },
    "more_fields": {
      "sql": "none",
      "result": "field_out_of_scope"
    },
    "grant_revoked_mid_read": {
      "sql": "row",
      "result": "authorization_changed_during_read"
    },
    "grant_already_revoked": {
      "sql": "none",
      "result": "grant_missing_or_revoked"
    },
    "outside_task": {
      "sql": "none",
      "result": "record_out_of_scope"
    },
    "wrong_cached_origin": {
      "sql": "none",
      "result": "tool_return_binding_mismatch"
    },
    "wrong_region_id_pair": {
      "sql": "empty",
      "result": "source_unavailable"
    },
    "old_cached_value": {
      "sql": "none",
      "result": "allowed",
      "same_state": false
    },
    "fresh_value": {
      "sql": "row",
      "result": "allowed",
      "same_state": true
    },
    "cache_after_db_revoke": {
      "sql": "none",
      "result": "allowed",
      "same_state": true
    },
    "cache_after_both_revoked": {
      "sql": "none",
      "result": "grant_missing_or_revoked"
    }
  }
};
