"""Token / latency / call counters for every LLM call in a run."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from deal_eval.schemas import RunMetrics


@dataclass
class LLMCallRecord:
    agent: str
    tokens_in: int
    tokens_out: int
    latency: float


class MetricsTracker:
    def __init__(self) -> None:
        self.llm_calls: list[LLMCallRecord] = []
        self.start_time: float = 0.0

    def start_run(self) -> None:
        self.start_time = time.time()
        self.llm_calls = []

    def record_call(self, agent: str, tokens_in: int, tokens_out: int, latency: float) -> None:
        self.llm_calls.append(LLMCallRecord(agent, tokens_in, tokens_out, latency))

    def snapshot(self) -> RunMetrics:
        total_calls = len(self.llm_calls)
        e2e = time.time() - self.start_time if self.start_time else 0.0
        total_tokens = sum(c.tokens_in + c.tokens_out for c in self.llm_calls)
        mean_latency = sum(c.latency for c in self.llm_calls) / max(total_calls, 1)
        mean_tokens = total_tokens / max(total_calls, 1)

        per_agent: dict[str, dict] = {}
        for c in self.llm_calls:
            if c.agent not in per_agent:
                per_agent[c.agent] = {"calls": 0, "tokens": 0, "latency": 0.0}
            per_agent[c.agent]["calls"] += 1
            per_agent[c.agent]["tokens"] += c.tokens_in + c.tokens_out
            per_agent[c.agent]["latency"] += c.latency

        return RunMetrics(
            total_llm_calls=total_calls,
            e2e_response_time_s=round(e2e, 2),
            mean_response_time_s=round(mean_latency, 2),
            total_tokens=total_tokens,
            mean_tokens_per_call=round(mean_tokens, 1),
            per_agent=per_agent,
        )


# Thread-local: each call to start_run() resets for the current run.
tracker = MetricsTracker()


def llm_invoke(llm: Any, messages: list, agent_name: str) -> str:
    """Invoke *llm* with *messages*, record metrics, return content string."""
    start = time.time()
    try:
        response = llm.invoke(messages)
        latency = time.time() - start
        tokens_in, tokens_out = 0, 0
        if hasattr(response, "usage_metadata") and response.usage_metadata:
            um = response.usage_metadata
            tokens_in = um.get("input_tokens", 0) if isinstance(um, dict) else getattr(um, "input_tokens", 0)
            tokens_out = um.get("output_tokens", 0) if isinstance(um, dict) else getattr(um, "output_tokens", 0)
        elif hasattr(response, "response_metadata"):
            rm = response.response_metadata or {}
            usage = rm.get("token_usage", rm.get("usage", {}))
            tokens_in = usage.get("prompt_tokens", 0)
            tokens_out = usage.get("completion_tokens", 0)
        tracker.record_call(agent_name, tokens_in, tokens_out, latency)
        return response.content
    except Exception:
        tracker.record_call(agent_name, 0, 0, time.time() - start)
        raise
