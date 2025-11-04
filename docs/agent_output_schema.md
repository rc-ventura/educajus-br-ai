# Padrão de Respostas dos Agentes (Pydantic)

## Objetivo
Padronizar a estrutura de saídas geradas pelos agentes da pipeline (iniciando pelo Auditor) usando modelos Pydantic imutáveis. Isso garante validação determinística, normalização automática e mensagens de erro ricas quando o LLM retorna formatos inesperados.

## Estrutura Compartilhada
Arquivo: `core/schemas/agent_outputs.py`

```python
class AgentAuditIssue(BaseModel):
    component: Literal["summary", "steps", "legal_basis", "quiz", "glossary", "follow_ups", "extra_references"]
    code: str = "ISSUE"
    severity: Literal["info", "warn", "error"] = "info"
    msg: str = ""

class AgentComponentScores(BaseModel):
    summary: confloat(ge=0, le=1) = 1.0
    steps: confloat(ge=0, le=1) = 1.0
    legal_basis: confloat(ge=0, le=1) = 1.0
    quiz: confloat(ge=0, le=1) = 1.0
    glossary: confloat(ge=0, le=1) = 1.0
    follow_ups: confloat(ge=0, le=1) = 1.0
    extra_references: confloat(ge=0, le=1) = 1.0

class AgentAuditResult(BaseModel):
    overall_score: confloat(ge=0, le=1) = 1.0
    component_scores: AgentComponentScores = AgentComponentScores()
    issues: List[AgentAuditIssue] = []
    reasoning: str = Field("", max_length=300)
```

Características principais:
- `frozen=True`: evita mutação acidental após validação.
- `confloat`: restringe notas entre 0 e 1 e já converte entradas str → float.
- `.model_validate_json(...)`: parse direto da string JSON retornada pelo LLM.
- `.as_dict()`: helper para exportar dict limpo (usado em `meta`).

## Atualização do Auditor
Arquivo: `core/agents/auditor_agent.py`
- Prompt reforçado com o schema esperado.
- Substituição da normalização manual por `AgentAuditResult.model_validate_json`.
- Fallback seguro retorna um `AgentAuditResult` com issue `PARSE_FAIL` caso a validação falhe.
- Logs agora exibem `component_scores` e `issues` já no formato padronizado.

## Próximos Passos
1. **Adotar o schema em outros agentes** – Redator/Professor podem expor metadados harmonizados (ex.: campos obrigatórios, contagem de fontes, etc.).
2. **Documentar convenções** – definir naming para `code`/`severity` e thresholds para gating.
3. **Testes automatizados** – adicionar unit tests que validem `AgentAuditResult` diante de respostas “tortas” do LLM.

## Como expandir
Para novos agentes, derive novos modelos neste módulo ou reutilize `AgentAuditResult` se a semântica for compatível. Exemplo:

```python
class AgentGenerationMeta(BaseModel):
    elapsed_ms: int
    model: str
    provider: str
```

Manter todos os schemas no diretório `core/schemas/` facilita governance e reforça consistência entre componentes.
