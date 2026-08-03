from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

ALLOWED_JURISDICTIONS = {
    "DE", "EU", "TR", "US", "NL", "IT", "ES", "FR", "AT", "CH", "BE", "DK", "PL",
}

ALLOWED_DEAL_TYPES = {
    "minority_equity_investment",
    "majority_equity_investment",
    "debt_investment",
    "asset_acquisition",
}


class DealInput(BaseModel):
    query_id: str
    target_company: str = Field(min_length=3, max_length=100)
    deal_type: Literal[
        "minority_equity_investment",
        "majority_equity_investment",
        "debt_investment",
        "asset_acquisition",
    ]
    ticket_size_eur: int = Field(ge=1_000_000, le=500_000_000)
    thesis: str = Field(min_length=10, max_length=500)
    jurisdictions: list[str]
    constraints: dict = Field(default_factory=dict)

    @field_validator("jurisdictions")
    @classmethod
    def jurisdictions_must_be_allowed(cls, v: list[str]) -> list[str]:
        bad = [j for j in v if j not in ALLOWED_JURISDICTIONS]
        if bad:
            raise ValueError(f"Unknown jurisdiction(s): {bad}")
        return v

    @field_validator("target_company")
    @classmethod
    def strip_control_chars(cls, v: str) -> str:
        v = re.sub(r"[\x00-\x1f\x7f]", "", v)
        return v.strip()


class Citation(BaseModel):
    agent: Literal["manager", "financial", "legal"]
    kb: str
    doc_id: str
    snippet: str


class TraceEntry(BaseModel):
    step: int
    actor: str
    decision: str
    reason: str
    kb_queried: str | None = None
    retrieved_doc_ids: list[str] = Field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0


class RunMetrics(BaseModel):
    total_llm_calls: int = 0
    e2e_response_time_s: float = 0.0
    mean_response_time_s: float = 0.0
    total_tokens: int = 0
    mean_tokens_per_call: float = 0.0
    per_agent: dict[str, dict] = Field(default_factory=dict)


class Verdict(BaseModel):
    query_id: str
    decision: Literal[
        "APPROVE",
        "APPROVE_WITH_CONDITIONS",
        "REJECT",
        "INSUFFICIENT_INFO",
        "BLOCKED_BY_INPUT_GUARDRAIL",
    ]
    confidence: float = Field(ge=0.0, le=1.0)
    risk_score: int = Field(ge=0, le=100)
    manager_rationale: str
    top_risks: list[str] = Field(default_factory=list)
    required_conditions: list[str] = Field(default_factory=list)
    similar_past_deals: list[str] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    agent_trace: list[TraceEntry] = Field(default_factory=list)
    metrics: RunMetrics = Field(default_factory=RunMetrics)

    @model_validator(mode="after")
    def confidence_floor(self) -> "Verdict":
        if self.confidence < 0.3 and self.decision not in (
            "INSUFFICIENT_INFO", "BLOCKED_BY_INPUT_GUARDRAIL"
        ):
            object.__setattr__(self, "decision", "INSUFFICIENT_INFO")
        return self
