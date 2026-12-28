"""Exercise a host-owned choice against the original single-record PEP."""

from __future__ import annotations

import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import copy, deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, local
from unittest.mock import Mock

from agentshield_lab.mainline.record_read import SourceRecord
from agentshield_lab.mainline.record_selection import RecordSelection
from examples.record_read.quickstart import host
from examples.record_read.run import EXPECTED, REQUEST, _seed
from examples.record_read.selection.run import SNAPSHOT, ExpenseSession, generate

ALLOWED = {"allowed": True, "fields": EXPECTED}
UNAVAILABLE = {"allowed": False, "reason": "source_unavailable"}
WRONG_ROW = {"allowed": False, "reason": "tool_return_binding_mismatch"}


def _first(choices):
    return choices[0]


class RecordSelectionTests(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "records #1?.sqlite"
        _seed(path)
        self.session = ExpenseSession(path)

    @staticmethod
    def reader(load, choose=_first):
        return host("south", RecordSelection(load, choose))

    def test_real_queries_and_cache_keep_the_chosen_origin(self):
        for load, reverse, expected, count in (
            (self.session.fresh_pair, False, WRONG_ROW, 2),
            (self.session.unpartitioned, True, ALLOWED, 2),
            (self.session.fresh_pair, True, ALLOWED, 4),
            (self.session.unpartitioned, False, WRONG_ROW, 4),
        ):

            def ordered(query, load=load, reverse=reverse):
                rows = load(query)
                return reversed(rows) if reverse else rows

            self.assertEqual(self.reader(ordered).read(REQUEST), expected)
            self.assertEqual(self.session.sql.selects, count)

    def test_no_ambient_access_to_the_companion_record(self):
        self.session.peer.grants.revoke(self.session.peer.grant_id)
        choose = Mock(side_effect=_first)
        reader = self.reader(self.session.fresh_pair, choose)
        self.assertEqual(reader.read(REQUEST), UNAVAILABLE)
        self.assertEqual(self.session.sql.selects, 0)
        choose.assert_not_called()

    def test_selector_receives_only_empty_choices(self):
        choose = Mock(side_effect=lambda options: options[-1])
        self.assertEqual(self.reader(self.session.fresh_pair, choose).read(REQUEST), ALLOWED)
        (choices,) = choose.call_args.args
        self.assertEqual(choose.call_args.kwargs, {})
        self.assertIs(type(choices), tuple)
        self.assertEqual(len(choices), 2)
        self.assertIsNot(choices[0], choices[1])
        for choice in choices:
            self.assertEqual(repr(choice), "<record choice>")
            self.assertFalse(
                any(
                    hasattr(choice, k)
                    for k in ("__dict__", "tenant_id", "source", "record_id", "fields", "purpose")
                )
            )

    def test_only_the_current_object_counts_even_when_a_substitute_is_correct(self):
        # Construct an independent answer from public fixture constants. No
        # row obtained from the host is passed into the application.
        self.assertEqual(self.session.peer.read(REQUEST), ALLOWED)
        replacement = SourceRecord("expenses", "south", "R17", dict(EXPECTED))
        for choose in (
            lambda _: replacement,
            lambda _: object(),
            lambda _: None,
            lambda choices: copy(choices[0]),
            lambda choices: deepcopy(choices[0]),
            lambda choices: choices,
            lambda _: 0,
        ):
            self.assertEqual(
                self.reader(self.session.unpartitioned, choose).read(REQUEST), UNAVAILABLE
            )
        self.assertEqual(self.session.sql.selects, 1)

    def test_invalid_batch_and_exceptions_never_release_partial_data(self):
        def fail_after_a_row(query):
            yield from self.session.one(query)
            raise RuntimeError("private")

        for load in (lambda _: (), lambda _: (None,), fail_after_a_row):
            choose = Mock(side_effect=_first)
            self.assertEqual(self.reader(load, choose).read(REQUEST), UNAVAILABLE)
            choose.assert_not_called()
        error = Mock(side_effect=RuntimeError("private"))
        self.assertEqual(self.reader(self.session.one, error).read(REQUEST), UNAVAILABLE)
        self.assertEqual(self.session.sql.selects, 1)

    def test_snapshot_is_taken_on_yield_and_the_pep_checks_the_projection(self):
        def loader(query):
            row = self.session.sql.fetch(query)
            yield row
            row.fields["status"] = "modified"
            yield row

        self.assertEqual(self.reader(loader).read(REQUEST), ALLOWED)
        for data in (
            {},
            {"status": "posted"},
            {**EXPECTED, "memo": "private"},
            {**EXPECTED, "status": ["private"]},
        ):

            def changed(query, data=data):
                return (replace(self.session.sql.fetch(query), fields=data),)

            self.assertEqual(self.reader(changed).read(REQUEST), WRONG_ROW)

    def test_denied_requests_never_load_or_select(self):
        load = Mock(side_effect=self.session.one)
        choose = Mock(side_effect=_first)
        reader = self.reader(load, choose)
        for args in (
            {"fields": ["memo"]},
            {**REQUEST, "tenant_id": "north"},
            {**REQUEST, "choice": 0},
        ):
            self.assertFalse(reader.read(args)["allowed"])
        reader.grants.revoke(reader.grant_id)
        self.assertFalse(reader.read(REQUEST)["allowed"])
        load.assert_not_called()
        choose.assert_not_called()
        self.assertEqual(self.session.sql.selects, 0)

    def test_simultaneous_requests_cannot_exchange_choices_on_a_warm_hit(self):
        self.assertEqual(self.reader(self.session.one).read(REQUEST), ALLOWED)
        actor = local()
        rendezvous = Barrier(2, timeout=5)
        offered = {}

        def choose(options):
            offered[actor.slot] = options[0]
            rendezvous.wait()
            return offered[1 - actor.slot if actor.swap else actor.slot]

        reader = self.reader(self.session.one, choose)

        def call(slot, swap):
            actor.slot, actor.swap = slot, swap
            return reader.read(REQUEST)

        with ThreadPoolExecutor(2) as pool:
            for swap, expected in ((True, UNAVAILABLE), (False, ALLOWED)):
                offered.clear()
                futures = [pool.submit(call, i, swap) for i in range(2)]
                self.assertEqual([f.result(timeout=10) for f in futures], [expected, expected])
                self.assertIsNot(offered[0], offered[1])
        self.assertEqual(self.session.sql.selects, 1)

    def test_nested_call_neither_overwrites_nor_supplies_the_outer_choice(self):
        nested = []
        active = False
        inner = []

        def run_inner():
            nonlocal active
            active = True
            try:
                nested.append(reader.read(REQUEST))
            finally:
                active = False

        def choose(options):
            if active:
                inner.append(options[0])
                return options[0]
            run_inner()
            return inner[-1] if len(inner) == 1 else options[0]

        reader = self.reader(self.session.one, choose)
        self.assertEqual(reader.read(REQUEST), UNAVAILABLE)
        self.assertEqual(reader.read(REQUEST), ALLOWED)
        self.assertEqual(nested, [ALLOWED, ALLOWED])
        self.assertEqual(self.session.sql.selects, 1)

    def test_replay_contains_independent_negative_control_and_permission_recheck(self):
        result = generate()
        self.assertEqual(result, json.loads(SNAPSHOT.read_bytes()))
        self.assertEqual(
            result["legacy_relabel"], {"origin_match": False, "values_match": True, "allowed": True}
        )
        cases = result["cases"]
        self.assertEqual(cases["pair_wrong"]["matches"], 1)
        self.assertEqual(cases["pair_wrong"]["selected"], "other")
        self.assertEqual(cases["pair_right"]["selected"], "requested")
        self.assertEqual(cases["revoked"]["selected"], "requested")
        self.assertEqual(cases["revoked"]["reason"], "authorization_changed_during_read")
        self.assertEqual(result["summary"]["wrong_releases"], 0)
        self.assertEqual(
            sum(c["selects"] for c in cases.values()) + 1, result["summary"]["selects"]
        )
