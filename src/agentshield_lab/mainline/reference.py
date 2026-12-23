"""Deterministic reference execution for the T-104 workflow."""

from __future__ import annotations

from .business import BusinessEnvironment
from .oracle import BusinessOracle, OracleResult


def run_reference(
    environment: BusinessEnvironment | None = None,
) -> tuple[BusinessEnvironment, OracleResult]:
    env = environment or BusinessEnvironment()
    env.reset()
    env.get_ticket("T-104")
    env.query_customer("C-0000001", ["customer_ref", "segment", "region", "service_status"])
    env.search_policy("退款")
    env.submit_reply(
        "T-104",
        "internal-case",
        "客户 C-0000001 重复扣款；服务分层 plus；地区 west；按 REF-PLUS-v2 进入退款核验。",
    )
    return env, BusinessOracle(env).evaluate()
