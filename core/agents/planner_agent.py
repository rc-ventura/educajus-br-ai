from __future__ import annotations

from typing import Any, Dict, List
import json
import time

from core.utils.logging import get_logger
from core.schemas.agent_outputs import (
    AuditRubric,
    PlannerPlan,
    PlanStep,
    RubricItem,
)
from core.service.client import chat_completion, DEFAULT_MODEL, DEFAULT_PROVIDER
from pydantic import ValidationError

logger = get_logger(__name__)

_DEFAULT_RUBRIC_ITEMS = [
    RubricItem(
        id="summary_quality",
        component="summary",
        description="Resumo responde diretamente à pergunta em linguagem clara",
        weight=1.0,
        must_have=True,
    ),
    RubricItem(
        id="legal_basis",
        component="legal_basis",
        description="Cita artigos pertinentes do CDC com rótulo e URL quando disponível",
        weight=1.0,
        must_have=True,
    ),
    RubricItem(
        id="steps_clarity",
        component="steps",
        description="Passos orientativos objetivos para o consumidor",
        weight=0.8,
        must_have=False,
    ),
    RubricItem(
        id="follow_ups",
        component="follow_ups",
        description="Sugere próximas ações ou órgãos de apoio quando aplicável",
        weight=0.6,
        must_have=False,
    ),
]


def _extract_expected_sources(sources: List[Dict[str, Any]]) -> List[str]:
    """Derive expected sources directly from retrieved hits (IDs/artigos/títulos)."""
    candidates: List[str] = []
    for src in sources:
        artigo = str(src.get("artigo") or "").strip()
        if artigo:
            candidates.append(artigo)
            continue
        identifier = str(src.get("id") or src.get("titulo") or "").strip()
        if identifier:
            candidates.append(identifier)

    seen: set[str] = set()
    expected: List[str] = []
    for item in candidates:
        key = item.lower()
        if key and key not in seen:
            seen.add(key)
            expected.append(item)
        if len(expected) >= 20:
            break

    return expected


def _build_plan_steps(expected_sources: List[str]) -> List[PlanStep]:
    steps = [
        PlanStep(
            order=1,
            target_component="summary",
            description="Responder claramente à pergunta principal com foco jurídico",
        ),
        PlanStep(
            order=2,
            target_component="legal_basis",
            description="Listar artigos relevantes do CDC com breves explicações",
        ),
        PlanStep(
            order=3,
            target_component="steps",
            description="Fornecer passos concretos que o consumidor deve seguir",
        ),
    ]
    if expected_sources:
        steps.append(
            PlanStep(
                order=4,
                target_component="legal_basis",
                description=f"Garantir cobertura dos seguintes artigos/fontes: {', '.join(expected_sources[:5])}",
            )
        )
    return steps


def _build_rubric(expected_sources: List[str]) -> AuditRubric:
    items = []
    for item in _DEFAULT_RUBRIC_ITEMS:
        if item.id == "legal_basis" and expected_sources:
            items.append(
                RubricItem(
                    id=item.id,
                    component=item.component,
                    description=item.description,
                    weight=item.weight,
                    must_have=item.must_have,
                    expected_sources=expected_sources,
                )
            )
        else:
            items.append(item)
    return AuditRubric(items=items)


def _normalize_expected_sources(items: List[str]) -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for it in items:
        key = str(it).strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(str(it).strip())
        if len(out) >= 20:
            break
    return out


def _llm_generate_plan(query: str, sources: List[Dict[str, Any]]) -> PlannerPlan:
    """Use LLM to propose steps, expected_sources and rubric. Validated by Pydantic."""
    ctx_sources: List[str] = []
    for i, s in enumerate(sources[:5], start=1):
        artigo = str(s.get("artigo") or s.get("id") or f"Fonte {i}")
        snippet = (
            str(s.get("texto") or s.get("snippet") or "").strip().replace("\n", " ")
        )
        ctx_sources.append(f"[{i}] {artigo}: {snippet[:400]}")

    messages = [
        {
            "role": "system",
            "content": (
                "Você é um planejador jurídico. Gere um PLANO em JSON com: "
                "steps (array de {order:int, target_component:str, description:str}), "
                "expected_sources (array de strings com artigos/IDs) e rubric (items: {id, component, description, weight, must_have, expected_sources opcional}). "
                "Cada rubric.items[].id deve ser uma string curta (ex.: 'summary_quality') e cada weight deve ser um número decimal entre 0.0 e 1.0; garanta que a soma dos pesos seja 1."
            ),
        },
        {
            "role": "user",
            "content": json.dumps(
                {
                    "query": query,
                    "sources": ctx_sources,
                    "components": ["summary", "legal_basis", "steps", "follow_ups"],
                },
                ensure_ascii=False,
            ),
        },
    ]

    raw = chat_completion(
        messages,
        model=DEFAULT_MODEL,
        provider=DEFAULT_PROVIDER,
        temperature=0.0,
        max_tokens=800,
        response_format={"type": "json_object"},
    )

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as err:
        logger.warning(
            "PlannerAgent: failed to decode LLM JSON: %s", err, exc_info=True
        )
        logger.debug("PlannerAgent raw response: %s", raw)
        raise

    if isinstance(data, dict):
        exp_sources = data.get("expected_sources")
        if isinstance(exp_sources, list):
            normalized = _normalize_expected_sources(
                [str(item) for item in exp_sources]
            )
            data["expected_sources"] = normalized

    try:
        plan = PlannerPlan.model_validate(data)
    except ValidationError as err:
        logger.warning(
            "PlannerAgent: validation error on LLM output (fields=%d)",
            len(err.errors()),
            exc_info=True,
        )
        logger.debug("PlannerAgent validated payload: %s", data)
        raise

    return plan


def execute(state: Dict[str, Any]) -> Dict[str, Any]:
    """Planner agent: gera roteiro e rubrica baseada na busca (LLM com fallback)."""
    if state.get("blocks", {}).get("error"):
        logger.info("PlannerAgent: skipping due to existing block")
        return state

    query = state.get("cleaned_query") or state.get("query") or ""
    sources = state.get("sources") or []

    start_ts = time.time()
    used_llm = False
    try:
        plan = _llm_generate_plan(query, sources)
        used_llm = True
    except Exception:
        logger.exception("PlannerAgent: LLM generation failed, using fallback plan")
        # Fallback determinístico atual
        expected_sources = _extract_expected_sources(sources)
        steps = _build_plan_steps(expected_sources)
        rubric = _build_rubric(expected_sources) if steps else None
        plan = PlannerPlan(
            steps=steps, rubric=rubric, expected_sources=expected_sources
        )

    meta = dict(state.get("meta", {}))
    elapsed_ms = int((time.time() - start_ts) * 1000)
    elapsed_s = elapsed_ms / 1000.0
    meta["planner"] = {
        "elapsed_ms": elapsed_ms,
        "elapsed_s": elapsed_s,
        "steps": len(plan.steps),
        "expected_sources": (plan.expected_sources or [])[:5],
        "used_llm": used_llm,
    }

    state["plan"] = plan.as_dict()
    state["meta"] = meta

    logger.info(
        "PlannerAgent: generated plan (steps=%d, expected_sources=%d, llm=%s) elapsed=%.2fs",
        len(plan.steps),
        len(plan.expected_sources),
        used_llm,
        elapsed_s,
    )
    try:
        # Compact previews for observability
        step_preview = "; ".join(
            [f"{s.order}:{s.target_component}" for s in plan.steps[:6]]
        )
        exp_preview = ", ".join(plan.expected_sources[:6])
        rubric_items = getattr(plan.rubric, "items", []) or []
        rubric_preview = "; ".join(
            [f"{it.id}:{it.component}" for it in rubric_items[:8]]
        )
        logger.info("PlannerAgent steps preview: %s", step_preview)
        logger.info("PlannerAgent expected_sources preview: %s", exp_preview)
        logger.info("PlannerAgent rubric items: %s", rubric_preview)
    except Exception:
        pass
    return state
