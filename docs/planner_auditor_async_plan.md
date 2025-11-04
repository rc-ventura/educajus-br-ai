---
description: Planner + Auditor rubric-driven workflow
---

# Planner & Auditor (Async Rubric Workflow)

## Objetivo
Construir um fluxo onde um Planner, posicionado após a Busca, gera um roteiro e uma rubrica de avaliação que servem como base para auditorias determinísticas e via LLM executadas de forma assíncrona. O objetivo é aumentar a qualidade explicável, habilitar gating/retry via thresholds e tornar a observabilidade mais rica.

## Visão Geral do Fluxo

1. **Triagem → Busca**: pipeline atual, agora produzindo `sources` consolidados.
2. **PlannerAgent (novo)**:
   - Entrada: `query`, `domain`, `sources` (top-k).
   - Saída:
     - `plan`: passos/entregáveis para Redator/Professor.
     - `audit_rubric`: itens com pesos, must-have, expected_sources.
   - Persistência: `state["plan"]`, `meta["rubric"]`.
3. **Redator/Professor**: recebem o plano como orientação para gerar o conteúdo.
4. **Auditor assíncrono**:
   - Enfileirado após Professor.
   - Consome `plan`, `rubric`, `blocks`, `sources`.
   - Executa checagens determinísticas (must-have, expected_sources).
   - Invoca LLM rubric-aware para scoring complementar.
   - Combina resultados numa nota final + issues (persistidos em `meta['auditor']['final']`).
5. **Gating/Retry/Router** (futuro): decide se reexecuta, bloqueia, ou apenas loga conforme thresholds da rubrica.

## Componentes e Schemas

### Novos Schemas Pydantic
- `RubricItem`: `{ id, component, description, weight: float, must_have: bool, expected_sources: List[str] }`
- `AuditRubric`: `{ items: List[RubricItem], thresholds: { pass: float, warn: float } }`
- `PlanStep`: `{ order: int, description: str, target_component: str }`
- `PlannerPlan`: `{ steps: List[PlanStep], rubric: AuditRubric, expected_sources: List[str] }`

### PlannerAgent
- Prompt híbrido (LLM + heurísticas) para gerar rubrica baseada em fontes recuperadas.
- fallback deterministic com mapa termo→artigos para CDC (MVP).
- Registrar artefatos em `meta`.

### Auditor (Async)
- Função idempotente invocada via executor/worker.
- Determinístico: checar must-haves, expected_sources, coerência de estrutura.
- LLM: prompt rubric-aware avaliando cada item (0..1) + justificativa.
- Fusão: cálculo ponderado conforme `weight`; aplicar thresholds (`pass`, `warn`).
- Persistir resultado em `meta['auditor']['final']` + logs estruturados.

## Roadmap de Implementação

### Fase 1 — Fundamentos
1. Criar schemas (`RubricItem`, `AuditRubric`, `PlanStep`, `PlannerPlan`).
2. Implementar `planner_agent` pós-Busca.
3. Atualizar `graph_pipeline` para incluir Planner e repassar plan/rubric no `state`.

### Fase 2 — Auditor rubric-aware
1. Extrair auditor atual para rodar como função/tool assíncrona.
2. Implementar checagens determinísticas baseadas na rubrica (must-have, expected_sources).
3. Criar prompt LLM rubric-aware e validar com `AgentAuditResult`.
4. Compor score final + thresholds; gravar em `meta['auditor']['final']`.

### Fase 3 — Integração & UX
1. Mecânica para receber resultado assíncrono (polling/store) sem travar resposta ao usuário.
2. Ajustar UI (Gradio) para exibir rubrica resumida e status da auditoria.
3. Implementar política de gating/retry inicial (ex.: score < pass → flag retry manual/automático).
4. Adicionar testes (Planner + Auditor) cobrindo dois cenários CDC.

## Próximos Passos Recomendados
1. Implementar os schemas e o Planner (Fase 1) — habilita rubrica básica.
2. Evoluir auditor para ler a rubrica (Fase 2, determinístico primeiro, LLM depois).
3. Integrar resultados no meta e expor na UI.

Com esse roadmap temos uma fundação clara para evoluir a qualidade e governança das respostas via auditoria rubric-driven.
