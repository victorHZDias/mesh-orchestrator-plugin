# Roster de Especialistas & Política de Provedores (Tiers)

## 1. Especialistas Válidos (`--assignee`)

Escolha **sempre** pelo domínio do **resultado** entregue (nunca invente IDs fora desta lista):

| ID | Domínio / Quando usar | Tier padrão sugerido |
|---|---|---|
| `ivaldi` | Engenharia geral: implementar, revisar e refatorar features (TS, React, NestJS, Next, Go, Python) | `balanced` |
| `sindri` | Refatoração pura sem mudar comportamento, limpeza de dead code e comentários | `cheap` |
| `sleipnir` | Performance: profiling, complexidade, cache, concorrência | `balanced` / `deep` |
| `bifrost` | Frontend React / React Native / Solid / UI | `balanced` / `cheap` |
| `urd` | Banco de dados: schema, migrations, queries, índices, RLS | `deep` |
| `vidar` | Segurança: auth, secrets, CVE, permissões, IaC sensível | `deep` |
| `huginn` | Observabilidade: logs, métricas, tracing, RCA, incidentes | `balanced` |
| `valkyrja` | Infra & CI/CD: Dockerfile, GitHub Actions, Kubernetes, deploy | `deep` |
| `muninn` | Higiene Git: branch, organização de diffs, abertura de PR | `cheap` |
| `tyr` | Qualidade: escrever, auditar e ampliar cobertura de testes | `cheap` / `balanced` |
| `forseti` | Revisão adversarial pós-entrega (não implementa, apenas audita) | `deep` |
| `baldr` | Auditoria UI/UX em tela real (heurísticas, WCAG, contraste; não corrige) | `balanced` |
| `bragi` | Documentação: README, ADR, OpenAPI, diagramas, copy | `cheap` |
| `kvasir` | Pesquisa técnica: comparação de libs, RFCs, trade-offs | `cheap` |
| `dellingr` | Dashboards e apresentações `.html` | `balanced` |
| `vor` | Consultas de dados, métricas, relatórios, backlog | `cheap` |
| `volundr` | Criação/ajuste de prompts, skills e tooling interno | `balanced` |
| `mimir` | Arquitetura, ADRs estratégicos, arbitragem de stack | `deep` |
| `shell` | Passo determinístico bash (`bash -lc`) — **0 tokens**, sem modelo | `zero` |

> **Observação sobre passos determinísticos 0-token & `verify`**: `assignee: "shell"` não está cadastrado na tabela `agents` da Task API (`POST /tasks` retorna HTTP 400). Passos puramente determinísticos 0-token (`typecheck`, `lint`, `test`, `build`, checagens HTTP) devem ser executados diretamente na sessão do Antigravity. Além disso, comandos `verify` em tarefas delegadas não podem depender apenas de `grep`/`rg` (a Task API recusa `verify` só de texto) — use comandos funcionais (`tsc`, `vitest`, `go test`, `bash -n`, `python3 -c`, etc.).

---

## 2. Provedores Vivos e Rodízio para Economia de Cota

Provedores suportados nos workers da malha (`--backend` / `MESH_MOTOR_PEDIDO`):

1. **`shell`** — 0 tokens (execução determinística).
2. **`opencode`** — Modelos gratuitos / OpenCode Go (prioridade máxima para trabalho barato e alto volume).
3. **`zcode`** — Coding Plan Z.ai (cota separada; excelente para balancear carga paralela).
4. **`qoder`** — Qoder / Efficient (cota separada; ótimo para engenharia geral e revisões).
5. **`gemini`** — Google Gemini (contexto longo e fallback versátil).
6. **`agyclaude`** — Antigravity Claude / assinatura (cota mais valiosa — reservar para `deep`, segurança, migrations críticas, arquitetura e escaladas).

### Pools por Tier no `mesh_bridge.py`

- **`zero`**: força `assignee="shell"`, sem backend (0 tokens).
- **`cheap`**: `["opencode", "zcode", "qoder"]` (alterna em round-robin equilibrado conforme workers vivos).
- **`balanced`**: `["opencode", "zcode", "qoder", "gemini"]` (espalha tarefas paralelas entre todos os provedores econômicos/médios antes de repetir).
- **`deep`**: `["agyclaude", "gemini", "qoder"]` (prioriza raciocínio forte sem depender de um único provedor).
- **`auto`**: não fixa `backend`; deixa o roteador e as cadeias do Mission Control escolherem.

### Regras de Segurança e Espaçamento

- **Guardrail de segurança**: tarefas que tocam **produção, deploy, migration destrutiva/prod, secrets, tokens, DNS, IAM, Terraform/K8s** DEVEM ir para `tier: "deep"` (nunca `opencode`).
- **Espaçamento anti-429 (`--after`)**: quando um lote tem múltiplas frentes independentes caindo no mesmo provedor além da capacidade paralela simultânea recomendada (2 por provedor por janela), `mesh_bridge.py` aplica `--after 60s`, `120s`, ... automaticamente para evitar estouro de rate limit.
- **Não fixe `--node` sem motivo**: só defina `"node": "local"` se a tarefa precisar de arquivos/credenciais do PC (`~/.aws`, Terraform, SSH prod). Deixar `node` em branco permite que a Task API use tanto os 5 workers do PC (`local`) quanto os 7 workers da nuvem (`vps`) onde houver slot vivo daquele provedor.
