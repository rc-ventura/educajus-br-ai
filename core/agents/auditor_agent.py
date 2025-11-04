from __future__ import annotations
from typing import Any, Dict, List
import os
import json
import time

from core.service.client import chat_completion, DEFAULT_PROVIDER
from core.utils.logging import get_logger
from core.schemas.agent_outputs import AgentAuditResult


logger = get_logger(__name__)

# Prefer a stronger model for auditing; override via AUDITOR_MODEL
AUDITOR_MODEL = os.getenv("AUDITOR_MODEL", os.getenv("LLM_AUDITOR_MODEL", "gpt-4o"))
AUDITOR_PROVIDER = os.getenv("AUDITOR_PROVIDER", DEFAULT_PROVIDER)


def execute(state: Dict[str, Any]) -> Dict[str, Any]:
    """LLM Auditor for Professor output (advisory, score only).

    - Inputs: query, blocks (Professor output), sources (for grounding).
    - Output: meta['auditor'] with overall score, per-component scores and issues.
    - Behavior: logs compact summary; no blocking, no UI changes.
    """
    blocks = state.get("blocks", {}) or {}
    if not isinstance(blocks, dict) or not blocks:
        return state

    # Short-circuit if the pipeline has already blocked earlier
    if any(
        state.get("blocks", {}).get(k)
        for k in ("error_pii", "error_scope", "error_insufficient_sources")
    ):
        return state

    query = state.get("cleaned_query") or state.get("query") or ""
    sources = state.get("sources", []) or []

    start_ts = time.time()
    audit_json = _audit_with_llm(query=query, blocks=blocks, sources=sources)
    elapsed_ms = int((time.time() - start_ts) * 1000)

    # Persist in meta, preserving previous stages (e.g., 'redator')
    meta = dict(state.get("meta", {}))
    auditor_meta = dict(meta.get("auditor", {}))
    auditor_meta["professor"] = {
        **audit_json,
        "elapsed_ms": elapsed_ms,
        "model": AUDITOR_MODEL,
        "provider": AUDITOR_PROVIDER,
    }
    meta["auditor"] = auditor_meta
    state["meta"] = meta

    # Log compact summary
    overall = audit_json.get("overall_score")
    component_scores = audit_json.get("component_scores") or {}
    issues = audit_json.get("issues") or []
    reasoning = audit_json.get("reasoning") or ""
    logger.info(
        "Auditor(Professor): overall=%.3f scores=%s issues=%s reasoning=%s elapsed=%dms",
        float(overall) if isinstance(overall, (int, float)) else -1.0,
        json.dumps(component_scores, ensure_ascii=False),
        json.dumps(issues, ensure_ascii=False),
        reasoning[:300],
        elapsed_ms,
    )

    return state


def _audit_with_llm(
    *, query: str, blocks: Dict[str, Any], sources: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """Call LLM to score Professor output. Returns a strict JSON dict.

    Expected JSON schema:
    {
      "overall_score": float 0..1,
      "component_scores": {
        "summary": float, "steps": float, "legal_basis": float,
        "quiz": float, "glossary": float, "follow_ups": float, "extra_references": float
      },
      "issues": [ {"component": str, "code": str, "severity": "info|warn|error", "msg": str } ],
      "reasoning": str
    }
    """
    # Compact sources (top 3 snippets) to help the model detect hallucinations
    snippets: List[str] = []
    for s in (sources or [])[:3]:
        artigo = str(s.get("artigo") or s.get("id") or "?")
        txt = str(s.get("texto") or s.get("snippet") or "").strip().replace("\n", " ")
        if txt:
            snippets.append(f"{artigo}: {txt[:480]}")

    user = {
        "query": query,
        "blocks": {
            "summary": blocks.get("summary"),
            "steps": blocks.get("steps"),
            "legal_basis": blocks.get("legal_basis"),
            "quiz": blocks.get("quiz"),
            "glossary": blocks.get("glossary"),
            "follow_ups": blocks.get("follow_ups"),
            "extra_references": blocks.get("extra_references"),
        },
        "source_snippets": snippets,
        "required_schema": {
            "overall_score": "float between 0 and 1 (higher is better)",
            "component_scores": {
                "summary": "float",
                "steps": "float",
                "legal_basis": "float",
                "quiz": "float",
                "glossary": "float",
                "follow_ups": "float",
                "extra_references": "float",
            },
            "issues": [
                {
                    "component": "string (summary|steps|legal_basis|quiz|glossary|follow_ups|extra_references)",
                    "code": "string identifier",
                    "severity": "info|warn|error",
                    "msg": "string describing the finding",
                }
            ],
            "reasoning": "string <= 300 chars",
        },
    }

    messages = [
        {
            "role": "system",
            "content": (
                "You are an expert legal educational content auditor. "
                "Evaluate the Agent's output for hallucinations and quality. "
                "Return STRICT JSON ONLY following exactly this schema: {overall_score: float 0..1, component_scores: {summary: float, steps: float, legal_basis: float, quiz: float, glossary: float, follow_ups: float, extra_references: float}, issues: [{component: string, code: string, severity: one of info|warn|error, msg: string}], reasoning: string <= 300 chars}. "
                "If you have no issues, return an empty list []. Ensure all floats are between 0 and 1 with at most 3 decimals."
            ),
        },
        {
            "role": "user",
            "content": (
                "Evaluate this object and produce STRICT JSON only, no extra text.\n\n"
                + json.dumps(user, ensure_ascii=False)
            ),
        },
    ]

    raw = chat_completion(
        messages,
        model=AUDITOR_MODEL,
        provider=AUDITOR_PROVIDER,
        temperature=0.0,
        max_tokens=500,
        response_format={"type": "json_object"},
    )

    try:
        return AgentAuditResult.model_validate_json(raw).as_dict()
    except Exception as exc:
        logger.warning("Auditor: validation failed (%s). Raw: %s", exc, raw[:400])
        fallback = AgentAuditResult(
            issues=[
                {
                    "component": "summary",
                    "code": "PARSE_FAIL",
                    "severity": "warn",
                    "msg": str(exc),
                }
            ]
        )
        return fallback.as_dict()
