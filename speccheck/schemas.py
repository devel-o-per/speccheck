"""
SpecCheck shared data formats ("forms").

FROZEN after Day 1. Any change needs both teammates to agree, and both
update their code the same day. Every specialist (S1, S2, S3) and the
coordinator read and write ONLY these models, so one agent's output can
feed the next agent's input.

Two kinds of models live here:
  1. Extraction models  - what the LLM fills in from a document.
     Kept simple (no nested optionals beyond one level) so LLM
     structured output is reliable.
  2. Result models      - what our code produces after checking,
     matching, and passing the Evidence Gate.
"""
from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Shared building blocks
# ---------------------------------------------------------------------------

class Citation(BaseModel):
    """Where a fact came from. Every claim we show carries one."""
    doc_id: str = Field(description="File name of the source document, e.g. 'spec_switchgear_us.pdf'")
    page: int = Field(description="1-based page number in the source document")
    quote: str = Field(description="Exact short text copied from that page (under 40 words) that supports the claim")
    # Set by our code (citations.py), never by the LLM:
    verified: bool = Field(default=False, description="True only after the quote was found on that page by our checker")


Operator = Literal[
    ">=",       # at least      (e.g. short-circuit rating >= 65 kA)
    "<=",       # at most       (e.g. sound level <= 85 dBA)
    "==",       # exactly       (e.g. voltage == 480 V)
    "range",    # between value and value_max
    "one_of",   # text must match one of the allowed options (value_text, '|' separated)
    "present",  # must be stated / included (e.g. 'UL 891 listed', 'factory test report')
]

Verdict = Literal[
    "complies",      # product meets the requirement, both citations verified
    "deviates",      # product clearly does not meet it, both citations verified
    "missing",       # the data sheet does not state it
    "needs_review",  # uncertain: failed the Evidence Gate -> human review queue
]

EquipmentType = Literal["switchgear", "switchboard", "generator", "transformer", "ups", "other"]


# ---------------------------------------------------------------------------
# 1. Extraction models (filled by the LLM)
# ---------------------------------------------------------------------------

class Requirement(BaseModel):
    """One checkable requirement extracted from a spec."""
    req_id: str = Field(description="Short stable id, e.g. 'R1', 'R2'")
    parameter: str = Field(description="What is being specified, in plain words, e.g. 'rated voltage', 'short-circuit rating', 'enclosure type', 'warranty'")
    operator: Operator
    value: Optional[float] = Field(default=None, description="Numeric value if any, e.g. 480")
    value_max: Optional[float] = Field(default=None, description="Upper bound when operator is 'range'")
    value_text: Optional[str] = Field(default=None, description="Text value if not numeric, e.g. 'NEMA 1' or 'UL 891|IEC 61439'")
    unit: Optional[str] = Field(default=None, description="Unit exactly as written, e.g. 'V', 'kA', 'kVA', 'Hz', 'dBA', 'years'")
    mandatory: bool = Field(default=True, description="False if the spec says 'preferred' or 'optional'")
    citation: Citation


class ProductFact(BaseModel):
    """One fact a supplier states about their product in a data sheet / submittal."""
    parameter: str = Field(description="Plain-words name, e.g. 'rated voltage'")
    value: Optional[float] = None
    value_max: Optional[float] = None
    value_text: Optional[str] = None
    unit: Optional[str] = None
    citation: Citation


class SpecExtraction(BaseModel):
    equipment_type: EquipmentType
    spec_style: Literal["US", "India", "other"] = Field(description="US (e.g. UL/NEMA/ANSI, 60 Hz) or India (e.g. IS/IEC, 50 Hz)")
    requirements: list[Requirement]


class SubmittalExtraction(BaseModel):
    manufacturer: Optional[str] = Field(default=None, description="Only if printed in the document")
    model_number: Optional[str] = Field(default=None, description="Only if printed in the document; never guess")
    equipment_type: EquipmentType
    facts: list[ProductFact]


class BidLineItem(BaseModel):
    description: str
    amount: Optional[float] = Field(default=None, description="Price for this line if stated")
    citation: Citation


class BidExclusion(BaseModel):
    description: str = Field(description="What the bidder excludes or qualifies, e.g. 'factory witness testing not included'")
    citation: Citation


class BidExtraction(BaseModel):
    vendor: str = Field(description="Bidder name exactly as printed")
    currency: str = Field(description="e.g. 'INR' or 'USD'")
    total_price: Optional[float] = None
    total_price_citation: Optional[Citation] = None
    lead_time_weeks_min: Optional[float] = Field(default=None, description="Lower bound of quoted lead time in weeks")
    lead_time_weeks_max: Optional[float] = Field(default=None, description="Upper bound; equal to min if a single number")
    lead_time_basis: Optional[str] = Field(default=None, description="e.g. 'after approved submittals', 'after PO'")
    lead_time_citation: Optional[Citation] = None
    claims_full_compliance: bool = Field(default=False, description="True if the bid states it fully complies with the spec")
    line_items: list[BidLineItem] = []
    exclusions: list[BidExclusion] = []


# ---------------------------------------------------------------------------
# 2. Result models (produced by our code)
# ---------------------------------------------------------------------------

class GateResult(BaseModel):
    """Evidence Gate outcome for one finding."""
    citations_verified: bool
    confidence: float = Field(ge=0.0, le=1.0)
    passed: bool
    reasons: list[str] = Field(default_factory=list, description="Why it passed or failed, in plain words")


class Finding(BaseModel):
    """S1 output: one requirement checked against one product."""
    requirement: Requirement
    product_fact: Optional[ProductFact] = None
    verdict: Verdict
    explanation: str
    gate: GateResult


class ComplianceReport(BaseModel):
    """S1 output for one submittal (one vendor's product) against one spec."""
    spec_doc: str
    submittal_doc: str
    vendor: Optional[str] = None
    model_number: Optional[str] = None
    findings: list[Finding]
    counts: dict[str, int] = Field(default_factory=dict, description="verdict -> count")


class Assumption(BaseModel):
    """A labeled assumption used in a ripple calculation (never hidden)."""
    name: str
    value_min: float
    value_max: float
    unit: str
    note: str


class LeveledBid(BaseModel):
    """S2 output row: one vendor's bid on a common scope."""
    vendor: str
    currency: str
    quoted_price: Optional[float] = None
    plugs: list[dict] = Field(default_factory=list, description="Excluded scope priced from another bid: {scope, amount, source_vendor, citation}")
    unpriced_gaps: list[str] = Field(default_factory=list)
    leveled_price: Optional[float] = None
    deviations: int = 0
    missing: int = 0
    lead_time_weeks_min: Optional[float] = None
    lead_time_weeks_max: Optional[float] = None
    citations: list[Citation] = []


class RiskItem(BaseModel):
    """S3 output: delivery risk for one vendor's package."""
    vendor: str
    need_by: Optional[date] = None
    order_date: Optional[date] = None
    expected_delivery_earliest: Optional[date] = None
    expected_delivery_latest: Optional[date] = None
    slack_days_min: Optional[int] = Field(default=None, description="Worst case: negative means late")
    slack_days_max: Optional[int] = None
    risk_level: Literal["low", "medium", "high", "unknown"]
    drivers: list[str] = Field(default_factory=list, description="What causes the risk, e.g. '2 deviations -> resubmittal delay'")
    actions: list[str] = Field(default_factory=list)
    assumptions: list[Assumption] = []
    citations: list[Citation] = []


class Conflict(BaseModel):
    """Coordinator output: specialists disagree -> human review."""
    kind: str = Field(description="e.g. 'bid_claims_compliance_but_deviations_found'")
    vendor: Optional[str] = None
    description: str
    citations: list[Citation] = []


class RunMeta(BaseModel):
    model: str
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0


class PackageReport(BaseModel):
    """Coordinator output: the full Ripple Check result for one package."""
    package_name: str
    compliance: list[ComplianceReport] = []
    bids: list[LeveledBid] = []
    risks: list[RiskItem] = []
    conflicts: list[Conflict] = []
    recommendation: Optional[str] = None
    recommendation_reasons: list[str] = []
    review_queue_count: int = 0
    meta: Optional[RunMeta] = None
