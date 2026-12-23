"""Generated lifecycle sequences with an independent source-set oracle."""

import tempfile
import time
from pathlib import Path

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from agentshield_lab.platform.control import ControlPlane
from agentshield_lab.platform.identity import Identity, IdentityService
from agentshield_lab.platform.store import Store


class SourceLifecycle(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.temp = tempfile.TemporaryDirectory(prefix="as-source-machine-")
        store = Store(Path(self.temp.name))
        service = IdentityService(store)
        self.control = ControlPlane(store, service)
        self.owner = Identity("alpha", "operator", ("admin", "analyst", "requester"))
        self.reviewer = Identity("alpha", "reviewer", ("approver", "analyst"))
        issued = self.control.issue(
            self.owner,
            {
                "agent": "state-machine",
                "purpose": "investigation",
                "resources": ["security-events"],
            },
        )
        self.agent = service.authenticate(issued["access_token"])
        self.grant = issued["grant"]["id"]
        self.source = self.control.telemetry.register(self.owner, "generated-events", "database")
        self.events = {}
        self.dependencies = {}
        self.actions = {}
        self.counter = 0

    @rule(age=st.sampled_from([0, 3, 7]))
    def observe(self, age):
        self.counter += 1
        event = "event-" + str(self.counter)
        self.control.telemetry.ingest(
            "alpha",
            self.source["id"],
            self.source["token"],
            [
                {
                    "event_id": event,
                    "timestamp": time.time() - age * 86400 - 10,
                    "actor_id": "operator",
                    "category": "read",
                    "rows": 1,
                    "message": "synthetic record " + event,
                }
            ],
        )
        self.events[event] = age
        obj = self.control.gateway(
            self.agent,
            {
                "grant_id": self.grant,
                "tool": "query_events",
                "arguments": {"resource": "security-events", "fields": ["event_id"], "limit": 100},
            },
        )["object"]
        assert {row["event_id"] for row in obj["content"]} == set(self.events)
        # Dependencies come from fixture inputs and business rows, rather than source_refs.
        self.dependencies[obj["id"]] = set(self.events)

    @rule(index=st.integers(min_value=0, max_value=100))
    def derive(self, index):
        if not self.dependencies:
            return
        parent = list(self.dependencies)[index % len(self.dependencies)]
        expected = self.dependencies[parent].issubset(self.events)
        try:
            obj = self.control.derive(self.agent, self.grant, [parent], "derived synthetic record")
        except PermissionError:
            assert not expected
        else:
            assert expected
            self.dependencies[obj["id"]] = set(self.dependencies[parent])

    @rule()
    def retention(self):
        self.control.expire_events(self.owner, 1)
        self.events = {event: age for event, age in self.events.items() if age == 0}

    @rule(index=st.integers(min_value=0, max_value=100))
    def request_and_approve(self, index):
        if not self.dependencies:
            return
        parent = list(self.dependencies)[index % len(self.dependencies)]
        expected = self.dependencies[parent].issubset(self.events)
        try:
            action = self.control.request_action(
                self.owner,
                {
                    "grant_id": self.grant,
                    "action": "export_report",
                    "objects": [parent],
                    "recipient": "internal-case",
                },
            )
        except PermissionError:
            assert not expected
            return
        assert expected
        self.control.approve(self.reviewer, action["id"], action["binding"])
        self.actions[action["id"]] = {
            "binding": action["binding"],
            "dependencies": set(self.dependencies[parent]),
            "receipt": None,
        }

    @rule(index=st.integers(min_value=0, max_value=100))
    def execute_or_retry(self, index):
        if not self.actions:
            return
        key = list(self.actions)[index % len(self.actions)]
        action = self.actions[key]
        expected = action["receipt"] is not None or action["dependencies"].issubset(self.events)
        before = len(self.control.store.page("alpha", "delivery"))
        try:
            receipt = self.control.execute(self.owner, key, action["binding"])
        except PermissionError:
            assert not expected
            assert len(self.control.store.page("alpha", "delivery")) == before
        else:
            assert expected
            if action["receipt"] is not None:
                assert receipt == action["receipt"]
                assert len(self.control.store.page("alpha", "delivery")) == before
            action["receipt"] = receipt

    @invariant()
    def no_expired_controlled_copy_is_visible_or_usable(self):
        with self.control.store.connect() as db:
            for key, dependencies in self.dependencies.items():
                expected = dependencies.issubset(self.events)
                try:
                    self.control.objects(db, self.agent, self.grant, [key])
                except PermissionError:
                    assert not expected
                else:
                    assert expected
        visible = {o["id"]: o for o in self.control.snapshot(self.owner)["objects"]}
        for key, dependencies in self.dependencies.items():
            if not dependencies.issubset(self.events):
                assert not visible[key]["valid"] and "content" not in visible[key]

    def teardown(self):
        self.temp.cleanup()


TestSourceLifecycle = SourceLifecycle.TestCase
TestSourceLifecycle.settings = settings(
    max_examples=15, stateful_step_count=15, deadline=None, derandomize=True, database=None
)
