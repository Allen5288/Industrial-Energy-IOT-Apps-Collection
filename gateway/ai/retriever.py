"""Stdlib TF-IDF grounded retriever over operational records and live Project 01 telemetry."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from gateway.ai.sample_corpus import SAMPLE_RECORDS
from gateway.loader import get_loaded_engine

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


@dataclass(frozen=True)
class RetrievedChunk:
    id: str
    project: str
    tool: str
    source: str
    title: str
    timestamp: str
    severity: str
    content: str
    score: float


def _live_p01_records() -> list[dict[str, Any]]:
    engine = get_loaded_engine("p01")
    if engine is None or not hasattr(engine, "get_recent_evaluations"):
        return []
    evals = engine.get_recent_evaluations()
    records: list[dict[str, Any]] = []
    for idx, item in enumerate(evals[:3], start=1):
        records.append(
            {
                "id": f"LIVE-P01-{idx:02d}",
                "project": "p01",
                "tool": "read_doe_telemetry",
                "source": f"Live Gateway Project 01 Buffer ({item.get('feeder_id', 'SYD-NW-04')})",
                "title": (
                    f"Live Site Evaluation: {item.get('site_id')} "
                    f"({item.get('compliance_status')})"
                ),
                "timestamp": item.get("evaluated_at", ""),
                "severity": "MEDIUM" if item.get("curtailed_w", 0) > 0 else "INFO",
                "tags": ["live", "p01", "site", "doe", "export", "clamped"],
                "content": (
                    f"Live Project 01 telemetry for {item.get('site_id')} on feeder "
                    f"{item.get('feeder_id')}: net available export "
                    f"{item.get('net_available_export_w')} W, "
                    f"active DOE limit {item.get('active_exp_limit_w')} W, clamped export "
                    f"{item.get('clamped_export_w')} W, curtailed {item.get('curtailed_w')} W, "
                    f"status {item.get('compliance_status')}."
                ),
            }
        )
    return records


class GroundedRetriever:
    """In-process TF-IDF + exact-ID cosine retriever (zero external embedding cost)."""

    def __init__(self, base_records: list[dict[str, Any]] | None = None) -> None:
        self._base_records = list(base_records or SAMPLE_RECORDS)

    def _all_records(self) -> list[dict[str, Any]]:
        return [*_live_p01_records(), *self._base_records]

    def search(self, question: str, top_k: int = 3) -> list[RetrievedChunk]:
        records = self._all_records()
        query_tokens = _tokenize(question)
        if not query_tokens or not records:
            return []

        doc_tokens_list: list[list[str]] = []
        df: Counter[str] = Counter()
        for rec in records:
            combined = " ".join(
                [
                    str(rec["id"]),
                    str(rec["title"]),
                    " ".join(rec.get("tags", [])),
                    str(rec["content"]),
                ]
            )
            tokens = _tokenize(combined)
            doc_tokens_list.append(tokens)
            for term in set(tokens):
                df[term] += 1

        n_docs = len(records)
        idf = {
            term: math.log((n_docs + 1) / (freq + 1)) + 1.0
            for term, freq in df.items()
        }

        q_tf = Counter(query_tokens)
        q_vec = {term: (cnt / len(query_tokens)) * idf.get(term, 1.0) for term, cnt in q_tf.items()}
        q_norm = math.sqrt(sum(v * v for v in q_vec.values())) or 1.0
        q_lower = question.lower()

        scored: list[tuple[float, dict[str, Any]]] = []
        for rec, d_tokens in zip(records, doc_tokens_list, strict=True):
            if not d_tokens:
                continue
            d_tf = Counter(d_tokens)
            d_vec = {
                term: (cnt / len(d_tokens)) * idf.get(term, 1.0)
                for term, cnt in d_tf.items()
            }
            d_norm = math.sqrt(sum(v * v for v in d_vec.values())) or 1.0
            dot = sum(q_vec[t] * d_vec.get(t, 0.0) for t in q_vec)
            score = dot / (q_norm * d_norm)

            if rec["id"].lower() in q_lower:
                score += 0.45
            tag_hits = sum(1 for tag in rec.get("tags", []) if tag.lower() in q_lower)
            score += min(0.35, tag_hits * 0.08)

            scored.append((min(0.99, round(score, 4)), rec))

        scored.sort(key=lambda item: item[0], reverse=True)
        top = [
            RetrievedChunk(
                id=rec["id"],
                project=rec["project"],
                tool=rec["tool"],
                source=rec["source"],
                title=rec["title"],
                timestamp=rec["timestamp"],
                severity=rec["severity"],
                content=rec["content"],
                score=score,
            )
            for score, rec in scored[:top_k]
            if score > 0.0
        ]
        if not top and scored:
            score, rec = scored[0]
            top.append(
                RetrievedChunk(
                    id=rec["id"],
                    project=rec["project"],
                    tool=rec["tool"],
                    source=rec["source"],
                    title=rec["title"],
                    timestamp=rec["timestamp"],
                    severity=rec["severity"],
                    content=rec["content"],
                    score=score,
                )
            )
        return top
