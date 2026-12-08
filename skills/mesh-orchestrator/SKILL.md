---
name: mesh-orchestrator
description: >-
  Orquestrador Master da malha Mesh do Victor. Use sempre que precisar diagnosticar workers vivos, planejar e quebrar um pedido em frentes paralelas (DAG), distribuir tarefas entre Antigravity + nós local e vps + nó shell com rodízio inteligente entre provedores (opencode, zcode, qoder, gemini, agyclaude) para economizar cotas, ou acompanhar entregas com verificação real.
---

# Mesh Master Orchestrator

Esta skill coordena a execução distribuída de qualquer pedido (feature, bugfix, refatoração, testes, investigação, infra ou design) entre a sessão atual do Antigravity e os workers da malha Mesh (PC `local` + nuvem `vps` + nó `shell` zero-token), preservando cotas de provedores tanto no PC quanto em sessões na nuvem.

## Localização portátil do script ponte

Resolva o caminho do `mesh_bridge.py` a partir desta skill (sem hardcode de usuário):

- Em plugin instalado globalmente: `${ANTIGRAVITY_PLUGINS_DIR:-$HOME/.gemini/config/plugins}/mesh-orchestrator/skills/mesh-orchestrator/scripts/mesh_bridge.py`
- Se estiver rodando a partir do repositório local ou customizado, use o caminho relativo `./scripts/mesh_bridge.py` desta skill.

Para referência de especialistas, provedores e variáveis de ambiente na nuvem:
- Especialistas e tiers: [roster-and-tiers.md](./references/roster-and-tiers.md)
- Sessões na nuvem vs PC: [cloud-and-env.md](./references/cloud-and-env.md)

---

## Fluxo Operacional em 7 Etapas

### 1. Diagnóstico de Saúde & Contexto
Antes de planejar a quebra:
1. Checar workers vivos, provedores disponíveis e fila recente:
   ```bash
   python3 "${ANTIGRAVITY_PLUGINS_DIR:-$HOME/.gemini/config/plugins}/mesh-orchestrator/skills/mesh-orchestrator/scripts/mesh_bridge.py" status --format table
   ```
2. Localizar o projeto canônico e sua branch base (`development` ou `main`):
   - No PC: ler `$HOME/Documentos/SecondBrain/Projetos/_mapa/mapa-projetos.md` (e `servidores-e-deploy.md` se envolver deploy/infra).
   - Em qualquer ambiente (PC ou nuvem): consultar `mesh_bridge.py projects --search "<nome>"`.
3. Consultar contexto prévio / memória semântica:
   - Se o MCP `mesh-memory` estiver conectado, chamar `memory_search` com `<projeto> <assunto>`.
   - Caso contrário (ex.: sessão na nuvem):
     ```bash
     python3 "${ANTIGRAVITY_PLUGINS_DIR:-$HOME/.gemini/config/plugins}/mesh-orchestrator/skills/mesh-orchestrator/scripts/mesh_bridge.py" memory-search "<projeto> <assunto>" --limite 5
     ```
4. Ler `AGENTS.md`, `CLAUDE.md`, `CONTEXT.md` ou `DESIGN-GUIDELINES.md` do projeto alvo se disponível localmente.

### 2. Análise & Quebra Ortogonal (DAG)
Quebre o pedido no **máximo de frentes independentes possíveis** (idealmente 2 a 8 frentes):
- **Regra anti-colisão**: duas frentes paralelas **nunca** devem editar o mesmo arquivo ou pasta. Cada frente roda em worktree isolada (`.mesh/<id>`) e abre seu próprio PR — sobreposição gera conflito de merge.
- Separe explicitamente:
  - Frentes paralelas independentes (`depends_on: []`).
  - Frentes dependentes que consomem entregas anteriores (`depends_on: ["$step1", "$step2"]`).
  - Etapas de recuperação em caso de falha (`depends_on_failure: ["$integracao"]`).
  - Passos puramente mecânicos/determinísticos (`tier: "zero"`, `assignee: "shell"`, 0 tokens).
- Se o pedido envolver criação/desenho de **interface visual / LP / tela / protótipo**, marque com `design: true` ou acione Open Design (`meshctl design rodar`).

### 3. Atribuição de Especialista, Plano e Provedor (Economia de Cota)
Para cada frente do DAG, defina:
1. **`assignee`**: escolha um ID válido do roster em [roster-and-tiers.md](./references/roster-and-tiers.md) (ex.: `ivaldi`, `bifrost`, `urd`, `tyr`, `vidar`, `valkyrja`, `muninn`, `forseti`, `baldr`, `sindri`, `sleipnir`, `huginn`, `bragi`, `kvasir`, `dellingr`, `vor`, `volundr`, `mimir` ou `shell`).
2. **`tier`** (ou `backend` explícito se o usuário pediu um motor específico):
   - `zero`: força `assignee="shell"` (0 tokens — builds, testes, checks HTTP).
   - `cheap`: rotaciona `opencode` -> `zcode` -> `qoder` (tarefas simples, docs, testes unitários, refactors pequenos, CSS/ajustes pontuais).
   - `balanced` (padrão): rotaciona `opencode` -> `zcode` -> `qoder` -> `gemini` (features de backend/frontend, bugfixes médios, PRs).
   - `deep`: rotaciona `agyclaude` -> `gemini` -> `qoder` (segurança `vidar`, migrations/SQL críticos `urd`, revisão adversarial `forseti`, arquitetura `mimir`, ou tarefas complexas de produção).
   - `auto`: omite `backend` e deixa o roteador do Mission Control decidir.
   - **Regra de segurança**: nunca use `opencode` quando a tarefa tocar produção, deploy, migration crítica, secrets, DNS, IAM ou Terraform/infra sensível (`tier: "deep"` obrigatório).
3. **`node`**:
   - Passe `"node": "local"` **somente** quando a tarefa exigir recursos locais do PC (`~/.aws`, Terraform, SSH prod, Docker local).
   - Em todo o resto, **omita `node`** para que a Task API balanceie automaticamente entre `local` e `vps` conforme carga e disponibilidade do provedor!
4. **Plano A (Antigravity local)**:
   - Se fizer sentido executar 1 frente rápida/interativa ou validação visual (`browser` subagent) aqui em paralelo enquanto os workers trabalham, isole essa frente em arquivos distintos (ou em worktree própria) para não colidir com a malha.

### 4. Contrato Estruturado de 4 Campos no `body` e `verify` Obrigatório
Toda tarefa com entregável DEVE conter `body` estruturado com estes 4 blocos + instruções anti-loop/regras invioláveis:

```text
1. task_objective
<Objetivo claro, escopo exato, projeto, branch base e insumos/dependências.>

2. execution_spec
<Arquivos/pastas permitidos, lógica esperada, regras de negócio, restrições técnicas.
Regras obrigatórias:
- Trabalhar exclusivamente em ramo próprio (nunca commitar direto em main/development).
- Mensagens em Conventional Commits (PT-BR), sem Co-Authored-By nem "Generated with".
- Nunca expor ou commitar .env/segredos; nunca rodar testes contra banco de produção.
- Anti-loop: se a mesma ação repetir 3x sem mudar estado, pare, releia o contexto e mude a abordagem.>

3. expected_output_contract
<Arquivos criados/alterados, branch/PR esperado, ou formato exato do artefato/relatório.>

4. definition_of_done
- Critério 1 (tipagem/build/lint): <ex.: typecheck e lint sem erros>
- Critério 2 (edge cases / comportamento): <casos de borda / isolamento multi-tenant / idempotência>
- Critério 3 (higiene): zero placeholders, TODOs mortos, código morto ou arquivos fora do escopo.
```

E **`verify`** obrigatório em toda entrega: comando shell concreto que só retorna exit `0` quando a entrega está pronta (ex.: `pnpm --filter @crm/api test -- comissao`, `go test ./taskapi/...`). Nunca use `echo`, `true` ou `grep` solto como `verify`.

### 5. Mostrar Resumo Compacto + Despachar Imediatamente
Salve o JSON do lote em `<artifactDir>/scratch/lote-<slug>.json` (ou `/tmp/lote-<slug>.json` na nuvem) com estrutura:

```json
{
  "project": "crm-salao",
  "pedido": "feat-filtro-unidade",
  "tasks": [
    {
      "step_id": "1",
      "title": "Migration e query por unidade",
      "assignee": "urd",
      "tier": "deep",
      "priority": "alta",
      "body": "...",
      "verify": "pnpm --filter @crm/db test"
    },
    {
      "step_id": "2",
      "title": "Endpoint API com filtro por unidade",
      "assignee": "ivaldi",
      "tier": "balanced",
      "depends_on": ["$1"],
      "body": "...",
      "verify": "pnpm --filter @crm/api test -- unidade"
    },
    {
      "step_id": "3",
      "title": "UI seletor de unidade no painel",
      "assignee": "bifrost",
      "tier": "cheap",
      "depends_on": [],
      "body": "...",
      "verify": "pnpm --filter @crm/admin typecheck"
    },
    {
      "step_id": "4",
      "title": "Rodar suíte completa de testes",
      "assignee": "shell",
      "tier": "zero",
      "depends_on": ["$2", "$3"],
      "body": "pnpm -r typecheck && pnpm -r test"
    }
  ]
}
```

1. Valide antes com `--dry-run`:
   ```bash
   python3 .../mesh_bridge.py dispatch --file /tmp/lote.json --dry-run
   ```
2. Mostre ao usuário uma tabela concisa da distribuição (Frente | Especialista | Nó | Provedor | Depende de | Espaçamento) e **dispare imediatamente** (sem `--dry-run`) — exceto se o usuário pediu apenas o plano ou se o lote envolve deploy/produção/push/merge/destrutivo.

### 6. Execução Paralela + Watcher Reativo (Zero Polling)
Assim que obtiver os IDs criados:
- Dispare o watcher em background via `run_command` (`WaitMsBeforeAsync: 500`, `NotificationTimeoutSeconds: 300`):
  ```bash
  python3 "${ANTIGRAVITY_PLUGINS_DIR:-$HOME/.gemini/config/plugins}/mesh-orchestrator/skills/mesh-orchestrator/scripts/mesh_bridge.py" watch <id1> <id2> ... --interval 20 --timeout 1800
  ```
- Se você assumiu alguma frente no **Plano A** (aqui no Antigravity), execute-a em paralelo agora!
- Quando não houver mais trabalho local pendente, informe os IDs despachados e **encerre o turno** (sem polling em loop) — o sistema notificará automaticamente quando o watcher concluir.

### 7. Consolidação, Evidência Real e Memória
Quando o watcher concluir:
1. Verifique o status real e os resultados de cada `task_id`.
2. Se houve abertura de PR ou trabalho em repositório local, confira com `gh pr list` / `gh pr view <n>` ou `git status` / testes locais — nunca presuma sucesso sem evidência.
3. Apresente um resumo objetivo: o que passou, o que falhou (com o erro real), links de PRs aguardando merge do Victor, e próximo passo.
4. Se houve decisão arquitetural, bug difícil resolvido ou preferência durável revelada, registre na memória (`memory_write` se o MCP `mesh-memory` estiver ativo).
