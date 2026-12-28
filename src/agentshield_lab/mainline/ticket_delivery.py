"""Single-session T-104 adapter from evidence-checked replies to a guarded local inbox.

A trusted host owns both administration interfaces. Expose only the inherited
PEP call surface to the requester. The recipient issuance has an independent
lifetime once created. Recovery uses neither a grant nor a send callback.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from .business import BusinessEnvironment
from .commit_guard import CommitGuard, Permit
from .contracts import Grant, Principal, TaskContext, content_digest
from .durable_outbox import DurableOutbox
from .outbox import OutboxError, OutboxItem
from .pep import GrantStore
from .receipt_closure import ReceiptClosure, Resolution
from .sender_resolution import SenderResolution
from .verified_reply import VerifiedReplyPEP

KEY = "T-104:internal-case:v1"


def _scope(grant: Grant) -> str:
    """Name a recipient grant for this exact host-side identity and source version."""
    return content_digest(
        json.dumps(
            [
                "t104-ticket-delivery-v1",
                grant.tenant_id,
                grant.subject_user_id,
                grant.subject_agent_id,
                grant.task_id,
                grant.session_id,
                grant.grant_id,
                grant.version,
            ],
            separators=(",", ":"),
        )
    )


@dataclass(frozen=True)
class DeliveryApproval:
    """Trusted original values for an operator decision, independent of a later queue read."""

    permit: Permit
    item: OutboxItem

    def _copy(self) -> DeliveryApproval:
        return DeliveryApproval(replace(self.permit), replace(self.item))


class ApprovalRetentionError(OutboxError):
    """The trusted host did not retain the original approval before binding."""


class _TicketOutbox:
    """Adapt the two BusinessEnvironment callbacks without sending twice."""

    def __init__(
        self,
        sender: SenderResolution,
        admin: CommitGuard,
        environment: BusinessEnvironment,
        retain_approval: Callable[[DeliveryApproval], bool | None] | None,
    ):
        self.retain_approval = retain_approval
        self.environment = environment
        self.sender, self.admin = sender, admin
        self.grant: Grant | None = None
        self.staged: OutboxItem | None = None
        self.original: DeliveryApproval | None = None

    def installed(self) -> bool:
        return self.environment.receiver is self and self.environment.outbox_store is self

    def enqueue(self, **fields) -> OutboxItem:
        if (
            not self.installed()
            or self.grant is None
            or self.original is not None
            or fields["idempotency_key"] != KEY
        ):
            raise PermissionError("Expected a new verified T-104 submission")
        self.staged = self.sender.stage(**fields)
        return replace(self.staged)

    def dispatch(
        self,
        *,
        idempotency_key: str,
        authorize: Callable[[OutboxItem], bool],
        deliver: Callable[[OutboxItem], str],
    ) -> OutboxItem | None:
        grant, item = self.grant, self.staged
        if (
            grant is None
            or item is None
            or item.idempotency_key != idempotency_key
            or self.original is not None
            or not self.installed()
            or authorize(replace(item)) is not True
        ):
            raise PermissionError("No current approval for this staged reply")
        permit = self.admin.issue(grant.tenant_id, _scope(grant), item)
        self.original = DeliveryApproval(permit, replace(item))
        if self.retain_approval is not None:
            # An issuance already exists. Failure leaves it for explicit
            # administrator review, without releasing the staged queue item.
            try:
                retained = self.retain_approval(self.original._copy())
            except Exception as error:
                raise ApprovalRetentionError("Could not retain approval") from error
            if retained is not None and retained is not True:
                raise ApprovalRetentionError("Host declined approval retention")
        self.sender.bind(idempotency_key, permit)
        # The same live PEP + business checks must pass again on the actual claim.
        result = self.sender.dispatch(
            idempotency_key, authorize=authorize, require_own_receipt=True
        )
        if result is not None and result.state == "delivered":
            # Let BusinessEnvironment perform its ordinary ticket/outbox update.
            # Its receiver callback below can only project an existing receipt.
            if not self.installed():
                raise PermissionError("The original ticket adapter is required")
            deliver(result)
        return result

    def lookup(self, item: OutboxItem) -> str | None:
        if self.original is None:
            return None
        return self.admin.receiver(self.original.permit).lookup(item)

    def deliver(self, item: OutboxItem) -> str:
        if (
            self.original is None
            or item.state != "delivered"
            or not item.receipt
            or self.lookup(item) != item.receipt
            or not self.sender.ledger.verify_enrolled(
                self.original.permit, item, Resolution("delivered", receipt=item.receipt)
            )
        ):
            raise OutboxError("No matching committed receipt")
        return item.receipt


class TicketDelivery(VerifiedReplyPEP):
    """One synthetic case in a new private directory. Use a serial, trusted host.

    A host may retain an independent approval copy before binding. The callback
    must finish synchronously, returning None or True on success. An exception
    or any other return value blocks release. It never supplies authority.
    """

    def __init__(
        self,
        directory: Path,
        principal: Principal,
        task: TaskContext,
        grants: GrantStore,
        grant_id: str,
        *,
        retain_approval: Callable[[DeliveryApproval], bool | None] | None = None,
    ):
        directory = directory.absolute()
        directory.mkdir(mode=0o700)
        self.admin = CommitGuard(directory / "recipient.sqlite")
        self.sender = SenderResolution(
            DurableOutbox(directory / "queue.sqlite"), ReceiptClosure(self.admin.path)
        )
        environment = BusinessEnvironment()
        self._bridge = _TicketOutbox(self.sender, self.admin, environment, retain_approval)
        environment.outbox_store = self._bridge
        environment.receiver = self._bridge
        super().__init__(environment, principal, task, grants, grant_id)

    @property
    def approval(self) -> DeliveryApproval | None:
        original = self._bridge.original
        if original is None:
            return None
        return original._copy()

    def _execute(self, tool: str, arguments: dict, *, expected_grant: Grant) -> dict:
        if tool != "submit_reply":
            return super()._execute(tool, arguments, expected_grant=expected_grant)
        # This immutable grant comes from the PDP-checked call. Never accept
        # a grant or a permit from reply arguments or a later "current" lookup.
        if self.environment is not self._bridge.environment or not self._bridge.installed():
            raise PermissionError("The original ticket adapter is required")
        if self._bridge.grant is not None:
            raise PermissionError("One submission at a time")
        self._bridge.grant = expected_grant
        try:
            return super()._execute(tool, arguments, expected_grant=expected_grant)
        finally:
            self._bridge.grant = None


def recover_delivery(directory: Path) -> Resolution:
    """Reopen only the two original stores. Verify or reconcile the queue without resending."""
    queue, recipient = (
        directory.absolute() / "queue.sqlite",
        directory.absolute() / "recipient.sqlite",
    )
    if not queue.is_file() or not recipient.is_file():
        raise FileNotFoundError("Both original delivery stores are required")
    sender = SenderResolution.reopen(queue, recipient)
    item = sender.reconcile(KEY)
    if item.state == "delivered":
        return Resolution("delivered", receipt=item.receipt)
    if item.state == "not_delivered":
        return Resolution("closed", proof=sender.proof(KEY))
    if item.state == "delivery_unknown":
        return Resolution("pending")
    raise OutboxError("No recoverable delivery")
