"""Real LangGraph investigation and durable human-review interrupts."""

from __future__ import annotations

import asyncio
import json
import threading
from typing import TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langsmith import tracing_context

from agentshield_lab.model_registry import TOOL_MODEL_NAMES

from .identity import Identity, authorize_current
from .investigator import Investigator
from .store import Store, digest, opaque_id


class InvestigationState(TypedDict, total=False):
    tenant: str
    subject: str
    incident: dict
    events: list[dict]
    model: str
    summary: str
    mode: str
    citations: list[dict]
    next_step: str
    agent_tools: list[dict]
    agent_grant: str
    data_object_id: str
    usage: dict
    narrative_verified: bool


class ReviewState(TypedDict, total=False):
    action: dict
    reviewer: dict
    reviewed: dict


class Workflows:
    def __init__(self, control):
        self.control = control
        self.store = control.store
        self.lock = threading.Lock()

    def investigate(self, identity, incident_id, model="none"):
        identity.require("analyst")
        with self.store.connect() as db:
            incident = Store.get(db, identity.tenant, "incident", incident_id)
            if not incident:
                raise KeyError("Incident not found")
            self.control.require_case_evidence(db, identity.tenant, incident["evidence"])
            events = []
            for ref in incident["evidence"]:
                row = db.execute(
                    "SELECT payload FROM events WHERE tenant=? AND source=? AND id=?",
                    (identity.tenant, ref["source"], ref["event_id"]),
                ).fetchone()
                if row:
                    events.append(json.loads(row[0]))
        if len(events) != len(incident["evidence"]):
            raise PermissionError("Evidence no longer available; do not invent an investigation")
        if model != "none" and model not in TOOL_MODEL_NAMES:
            raise ValueError("Choose an allowlisted local model")

        def summarize(state):
            citations = [dict(ref) for ref in incident["evidence"]]
            summary = " → ".join(f"{e['category']}({e['event_id']})" for e in state["events"])
            mode = "deterministic-evidence-workflow"
            extra = {}
            if model != "none":
                with self.control.model_slot():
                    extra = asyncio.run(
                        Investigator(self.control, identity, incident, events).run(model)
                    )
                summary, mode = extra.pop("summary"), extra.pop("mode")
            return {"summary": summary, "mode": mode, "citations": citations, **extra}

        def recommend(state):
            # Recommendation is deterministic and has no authority to execute a response.
            return {
                "next_step": "Verify identity and purpose; "
                "request reviewed grant revocation if confirmed"
            }

        graph = StateGraph(InvestigationState)
        graph.add_node("read_only_analysis", summarize)
        graph.add_node("propose_review", recommend)
        graph.add_edge(START, "read_only_analysis")
        graph.add_edge("read_only_analysis", "propose_review")
        graph.add_edge("propose_review", END)
        with tracing_context(enabled=False):
            result = graph.compile().invoke(
                {
                    "tenant": identity.tenant,
                    "subject": identity.subject,
                    "incident": incident,
                    "events": events,
                    "model": model,
                }
            )
        record = {
            "id": opaque_id("investigation"),
            "incident_id": incident_id,
            "actor": identity.subject,
            "summary": result["summary"],
            "mode": result["mode"],
            "citations": result["citations"],
            "next_step": result["next_step"],
            "effects": [],
            "framework": "langgraph",
            **{
                key: result[key]
                for key in (
                    "agent_tools",
                    "agent_grant",
                    "data_object_id",
                    "usage",
                    "narrative_verified",
                )
                if key in result
            },
        }
        with self.store.connect(write=True) as db:
            authorize_current(db, identity, "analyst")
            if record.get("agent_grant"):
                self.control.active_grant(db, identity, record["agent_grant"])
                self.control.objects(
                    db, identity, record["agent_grant"], [record["data_object_id"]]
                )
            self.control.require_case_evidence(db, identity.tenant, record["citations"])
            Store.put(db, identity.tenant, "investigation", record["id"], record)
            Store.audit(
                db,
                identity.tenant,
                identity.subject,
                "incident.investigate",
                incident_id,
                {"investigation": record["id"], "mode": result["mode"]},
            )
        return record

    def visible_investigations(self, identity):
        identity.require("analyst")
        visible = []
        with self.store.connect() as db:
            authorize_current(db, identity, "analyst")
            for record in Store.all(db, identity.tenant, "investigation"):
                if record["actor"] != identity.subject:
                    continue
                try:
                    if record.get("agent_grant"):
                        self.control.active_grant(db, identity, record["agent_grant"])
                        self.control.objects(
                            db, identity, record["agent_grant"], [record["data_object_id"]]
                        )
                    self.control.require_case_evidence(db, identity.tenant, record["citations"])
                    visible.append(record)
                except PermissionError:
                    continue
        return visible[-200:]

    def _review_graph(self, saver, tenant):
        def await_review(state):
            review = interrupt(
                {
                    "approval_id": state["action"]["id"],
                    "binding": state["action"]["binding"],
                    "action": state["action"]["action"],
                }
            )
            reviewer = Identity(tenant, review["subject"], tuple(review["roles"]))
            with self.store.connect() as db:
                current = Store.get(db, tenant, "subject", reviewer.subject)
            if not current or not current["active"] or "approver" not in current["roles"]:
                raise PermissionError("Reviewer no longer authorized")
            result = self.control.approve(
                reviewer, state["action"]["id"], review["binding"], review["approve"]
            )
            return {"reviewed": result}

        graph = StateGraph(ReviewState)
        graph.add_node("human_review", await_review)
        graph.add_edge(START, "human_review")
        graph.add_edge("human_review", END)
        return graph.compile(checkpointer=saver)

    @staticmethod
    def _thread(tenant, approval_id):
        return {"configurable": {"thread_id": digest([tenant, approval_id])}}

    def request(self, identity, payload):
        action = self.control.request_action(identity, payload)
        self.ensure_checkpoint(identity.tenant, action)
        return action

    def ensure_checkpoint(self, tenant, action):
        # Existing DB action is authoritative; a missing checkpoint can be rebuilt safely.
        with (
            self.lock,
            tracing_context(enabled=False),
            SqliteSaver.from_conn_string(str(self.store.directory / "reviews.sqlite")) as saver,
        ):
            graph = self._review_graph(saver, tenant)
            config = self._thread(tenant, action["id"])
            if not graph.get_state(config).values:
                graph.invoke({"action": action}, config)

    def review(self, identity, approval_id, binding, approve=True):
        identity.require("approver")
        with self.store.connect() as db:
            action = Store.get(db, identity.tenant, "approval", approval_id)
        if not action:
            raise KeyError("Approval not found")
        # DB authorization is checked even when a completed graph has a cached result.
        self.control.approve(identity, approval_id, binding, approve)
        self.ensure_checkpoint(identity.tenant, action)
        with (
            self.lock,
            tracing_context(enabled=False),
            SqliteSaver.from_conn_string(str(self.store.directory / "reviews.sqlite")) as saver,
        ):
            graph = self._review_graph(saver, identity.tenant)
            result = graph.invoke(
                Command(
                    resume={
                        "subject": identity.subject,
                        "roles": identity.roles,
                        "binding": binding,
                        "approve": approve,
                    }
                ),
                self._thread(identity.tenant, approval_id),
            )
        return result["reviewed"]
