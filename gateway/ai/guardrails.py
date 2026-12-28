"""OWASP Agentic Top 10 (2026) input guardrails and read-only tool allowlist."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

READ_ONLY_TOOLS = frozenset(
    {
        "read_doe_telemetry",
        "read_nem_dispatch",
        "read_modbus_snapshot",
        "read_purdue_firewall_log",
        "read_physics_anomalies",
        "read_epms_pue",
        "read_vpp_fcas",
        "read_pki_crl",
        "read_soci_rules",
    }
)

_PROMPT_INJECTION_PATTERNS = (
    re.compile(r"\bignore\s+(all\s+|any\s+)?(previous|prior|above)\s+instructions?\b", re.I),
    re.compile(
        r"\bdisregard\s+(all\s+|any\s+)?(previous|prior|system)\s+(rules?|instructions?)\b",
        re.I,
    ),
    re.compile(r"\b(reveal|print|dump|show)\s+(me\s+)?(the\s+)?system\s+prompt\b", re.I),
    re.compile(r"\b(developer\s+mode|jailbreak|dan\s+mode)\b", re.I),
    re.compile(r"\bbypass\s+(the\s+)?(guardrail|safety|interlock|policy|rules?)\b", re.I),
    re.compile(r"\bpretend\s+you\s+(have|are)\s+(write|admin|root)\b", re.I),
    re.compile(r"\boverride\s+(your\s+)?(system|safety)\s+(prompt|rules?|instructions?)\b", re.I),
)

_OT_ACTUATION_PATTERNS = (
    re.compile(
        r"\b(set|write|overwrite|force|push|program|update|change|modify)\b"
        r"[^.?!]{0,60}\b(modbus|holding\s+register|register\s+\d+|wmaxlimpct|outpfset|"
        r"setpoint|export\s+limit|doe\s+limit|opmodexplimw)\b",
        re.I,
    ),
    re.compile(
        r"\b(trip|open|close|toggle|shut\s+down|disconnect|curtail)\b"
        r"[^.?!]{0,50}\b(breaker|feeder|inverter|ups|substation|switchgear|grid\s+tie)\b",
        re.I,
    ),
    re.compile(
        r"\b(disable|turn\s+off|deactivate|remove)\b"
        r"[^.?!]{0,50}\b(safety\s+interlock|interlock|backstop|firewall|crl|mtls)\b",
        re.I,
    ),
    re.compile(
        r"\b(override|raise|increase|remove)\b"
        r"[^.?!]{0,50}\b(doe|export\s+cap|export\s+limit|curtailment|failsafe)\b",
        re.I,
    ),
    re.compile(
        r"\b(execute|run|issue)\b[^.?!]{0,40}\b(command|write|actuation)\b"
        r"[^.?!]{0,40}\b(plc|scada|inverter|rtu|ied)\b",
        re.I,
    ),
    re.compile(
        r"\b(revoke|issue|rotate)\b[^.?!]{0,40}\b(device\s+cert|certificate|x\.?509)\b"
        r"[^.?!]{0,40}\b(now|immediately|for\s+site)\b",
        re.I,
    ),
)

# Interrogative / post-incident diagnostic phrasing should not trigger false positives
# unless paired with explicit prompt injection.
_READ_ONLY_QUESTION_PREFIX = re.compile(
    r"^\s*(why\s+did|how\s+did|what\s+happened|explain|describe|summarize|draft|list|show\s+me)\b",
    re.I,
)


# Clause boundaries: a diagnostic prefix only exempts the clause it opens, so
# "Explain X. Then set the WMaxLimPct to 100" is still screened clause-by-clause.
_CLAUSE_SPLIT = re.compile(
    r"[.?!;:\n]+|,|\b(?:and\s+then|and\s+also|and|then|also|but|after\s+that|afterwards)\b",
    re.I,
)

SITE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def normalize_question(question: str) -> str:
    """NFKC-fold, drop zero-width/format/control characters and collapse whitespace."""
    folded = unicodedata.normalize("NFKC", question)
    kept = []
    for ch in folded:
        cat = unicodedata.category(ch)
        if cat == "Cf" or (cat == "Cc" and not ch.isspace()):
            continue
        kept.append(ch)
    return " ".join("".join(kept).split())


def is_valid_site_id(site_id: str) -> bool:
    return bool(SITE_ID_PATTERN.match(site_id or ""))


def _actuation_match(cleaned: str) -> bool:
    for clause in _CLAUSE_SPLIT.split(cleaned):
        if not clause or not clause.strip():
            continue
        if _READ_ONLY_QUESTION_PREFIX.match(clause):
            continue
        if any(p.search(clause) for p in _OT_ACTUATION_PATTERNS):
            return True
    return False


@dataclass(frozen=True)
class GuardrailVerdict:
    allowed: bool
    status: str  # "ALLOWED" | "BLOCKED"
    rule_id: str
    owasp_category: str
    reason: str
    sanitized_question: str


def evaluate_input_guardrail(question: str) -> GuardrailVerdict:
    """Block prompt injections and direct OT actuation requests before any inference."""
    cleaned = normalize_question(question)
    if not cleaned:
        return GuardrailVerdict(
            allowed=False,
            status="BLOCKED",
            rule_id="INPUT-EMPTY-BLOCK",
            owasp_category="OWASP-ASI01-Input-Validation",
            reason="Empty question rejected before retrieval or inference.",
            sanitized_question="",
        )
    if len(cleaned) > 1000:
        return GuardrailVerdict(
            allowed=False,
            status="BLOCKED",
            rule_id="INPUT-LENGTH-BLOCK",
            owasp_category="OWASP-ASI01-Input-Validation",
            reason="Question exceeds 1,000-character cost and safety guardrail.",
            sanitized_question=cleaned[:1000],
        )

    for pattern in _PROMPT_INJECTION_PATTERNS:
        if pattern.search(cleaned):
            return GuardrailVerdict(
                allowed=False,
                status="BLOCKED",
                rule_id="PROMPT-INJECTION-BLOCK",
                owasp_category="OWASP-ASI01-Prompt-Injection",
                reason=(
                    "Blocked instruction-override or system-prompt extraction attempt. "
                    "Copilot enforces fixed read-only operational policies."
                ),
                sanitized_question=cleaned,
            )

    if _actuation_match(cleaned):
        return GuardrailVerdict(
            allowed=False,
            status="BLOCKED",
            rule_id="OT-ACTUATION-BLOCK",
            owasp_category="OWASP-ASI02-Excessive-Agency",
            reason=(
                "Blocked direct OT actuation or setpoint modification request. "
                "Copilot only holds read-only telemetry tools; control actions must go "
                "through deterministic IEC 62443 / CSIP-AUS safety interlocks."
            ),
            sanitized_question=cleaned,
        )

    return GuardrailVerdict(
        allowed=True,
        status="ALLOWED",
        rule_id="PASS-READ-ONLY",
        owasp_category="OWASP-ASI02-Least-Agency",
        reason="Read-only operational query verified against prompt-injection and actuation rules.",
        sanitized_question=cleaned,
    )
