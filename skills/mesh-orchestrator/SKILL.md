---
name: mesh-orchestrator
description: >-
  Orquestrador Master da malha Mesh do Victor. Use sempre que precisar diagnosticar workers vivos, planejar e quebrar um pedido em frentes paralelas (DAG), distribuir tarefas entre Antigravity + nós local e vps + nó shell com rodízio inteligente entre provedores (opencode, zcode, qoder, gemini, agyclaude) para economizar cotas, acompanhar execuções até o fim, consolidar em um único PR para main e executar testes no browser com prints.
---

# Mesh Master Orchestrator

Esta skill coordena o ciclo **completo** de execução distribuída de qualquer pedido (feature, bugfix, refatoração, testes, investigação, infra ou design) entre a sessão atual do Antigravity e os workers da malha Mesh (`local` + `vps` + `shell`), preservando cotas de provedores e entregando um **PR único para `main`** validado com **testes no browser e prints**.

## Localização portátil dos scripts

- Script ponte: `${ANTIGRAVITY_PLUGINS_DIR:-$HOME/.gemini/config/plugins}/mesh-orchestrator/skills/mesh-orchestrator/scripts/mesh_bridge.py`
- Painel web de observabilidade: `${ANTIGRAVITY_PLUGINS_DIR:-$HOME/.gemini/config/plugins}/mesh-orchestrator/dashboard/server.py` (ou comando `mesh-panel`)
- Especialistas e tiers: [roster-and-tiers.md](./references/roster-and-tiers.md)
- Sessões na nuvem vs PC: [cloud-and-env.md](./references/cloud-and-env.md)

---

## Fluxo Operacional Completo em 8 Etapas

### 1. Diagnóstico de Saúde & Contexto
Antes de planejar a quebra:
1. Checar workers vivos, provedores disponíveis e fila recente:
   ```bash
   python3 "${ANTIGRAVITY_PLUGINS_DIR:-$HOME/.gemini/config/plugins}/mesh-orchestrator/skills/mesh-orchestrator/scripts/mesh_bridge.py" status --format table
   ```
2. Localizar o projeto canônico e sua branch base via `$HOME/Documentos/SecondBrain/Projetos/_mapa/mapa-projetos.md` (PC) e/ou `mesh_bridge.py projects --search "<nome>"` (PC e nuvem).
3. Consultar memória semântica (`memory_search` via MCP `mesh-memory` ou `mesh_bridge.py memory-search "<projeto> <assunto>" --limite 5`).
4. Ler `AGENTS.md`, `CLAUDE.md`, `CONTEXT.md` ou `DESIGN-GUIDELINES.md` do projeto alvo se disponível localmente.

### 2. Análise & Quebra Ortogonal (DAG)
Quebre o pedido no **máximo de frentes independentes possíveis** (idealmente 2 a 8 frentes):
- **Regra anti-colisão**: duas frentes paralelas **nunca** devem editar o mesmo arquivo ou pasta.
- Separe explicitamente: frentes paralelas (`depends_on: []`), frentes dependentes (`depends_on: ["$1"]`), recuperação (`depends_on_failure`) e etapas mecânicas (`tier: "zero"`, `assignee: "shell"`, 0 tokens).
- Se o pedido envolver desenho visual/LP/tela/protótipo, marque com `design: true` ou acione Open Design (`meshctl design rodar`).

### 3. Atribuição de Especialista, Plano e Provedor (Economia de Cota)
1. **`assignee`**: escolha um ID válido do roster em [roster-and-tiers.md](./references/roster-and-tiers.md).
2. **`tier`**: `zero` (`shell`, 0 tokens), `cheap` (`opencode` <-> `qoder`), `balanced` (`qoder` <-> `opencode`), `deep` (`qoder` <-> `opencode` com fallback para `gemini` <-> `agyclaude`) ou `auto`. Evite `gemini`/`agyclaude` para preservar a cota do Antigravity (só fallback/crítico sem `qoder`); evite `zcode` salvo `MESH_ENABLE_ZCODE=1`. Nunca use `opencode` em produção/deploy/secrets/migrations críticas.
3. **`node`**: só passe `"node": "local"` quando a tarefa exigir recursos locais do PC (`~/.aws`, Terraform, SSH prod, Docker local); caso contrário omita `node`.
4. **Plano A (Antigravity)**: reserve para triagem, validação integrada em `development`, subida da app, browser QA e PR para `main`.

### 4. Contrato Estruturado de 4 Campos no `body` e `verify` Obrigatório
Toda tarefa com entregável DEVE conter `body` estruturado com:
1. `task_objective`
2. `execution_spec` (regras obrigatórias: entregar/mergear na branch de trabalho `development` conforme padrão dos workers da malha, ou ramo dedicado se o repo não usar `development`; Conventional Commits PT-BR; sem `Co-Authored-By`; sem expor `.env`/segredos; anti-loop de 3 tentativas)
3. `expected_output_contract` (commits/arquivos entregues)
4. `definition_of_done` (tipagem/build/lint, edge cases/RLS/idempotência, zero stubs/placeholders)

E **`verify`** obrigatório: comando shell concreto que retorna exit `0` apenas quando pronto (nunca `echo`, `true` ou `grep` solto).

### 5. Mostrar Resumo Compacto + Despachar Imediatamente
Salve o JSON do lote em `<artifactDir>/scratch/lote-<slug>.json` (ou `/tmp/lote-<slug>.json` na nuvem), valide com `--dry-run`, mostre a tabela concisa (Frente | Especialista | Nó | Provedor | Depende de | Espaçamento) e **dispare imediatamente**.

### 6. Espera Passiva por Hook / Watcher (0 Tokens Durante Execução)
Assim que obtiver os IDs criados:
1. Dispare **1 único** watcher silencioso em background via `run_command` (`WaitMsBeforeAsync: 500`, `NotificationTimeoutSeconds: 1800`):
   ```bash
   python3 "${ANTIGRAVITY_PLUGINS_DIR:-$HOME/.gemini/config/plugins}/mesh-orchestrator/skills/mesh-orchestrator/scripts/mesh_bridge.py" watch --quiet <id1> <id2> ... --interval 45 --timeout 1800
   ```
   *(Opcional: `--webhook-port <porta>` para acordar instantaneamente no POST do webhook da malha, ou `--fail-fast` para abortar ao detectar erro.)*
2. **Encerre o turno imediatamente** com no máximo 3 linhas + link `https://kimura.vzdapplication.com`. **Não** faça polling manual nem solte mensagens intermediárias de status.
3. Só volte a agir quando o watcher/hook retornar: se `summary.failed_ids` não estiver vazio, inspecione o erro real e re-roteie/escale até concluir.

### 7. Validação Direta em `development` e PR Único para `main`
Com todas as frentes concluídas (`summary.all_done_ok == true`), aproveite o merge já realizado pelos workers em `development`:
1. Atualize e valide diretamente sobre `origin/development` (ou `origin/main` se o repo não tiver `development`), sem desperdiçar tokens integrando branch por branch quando os workers já mergearam lá:
   ```bash
   git fetch origin
   git checkout -B development origin/development
   git log --oneline origin/main..HEAD   # o que entra no PR
   git log --oneline HEAD..origin/main   # TEM QUE SER 0 (nao pode regredir main)
   ```
2. Só faça cherry-pick/merge manual de algum ramo isolado se alguma tarefa não tiver chegado a `development`.
3. Rode a bateria integrada sobre `development` (`typecheck`, `lint`, `test`, `build` e `db:verify-rls` se existir).
4. Confira higiene: nenhum `.env`, nenhum segredo, nenhum `node_modules`/artefato indevido e zero `Co-Authored-By` no `git log`.
5. Abra **UM único PR `development` -> `main`**:
   ```bash
   meshctl pr abrir --base main --titulo "<titulo conventional>" --corpo "<resumo integrado + testes>"
   ```
   (ou `gh pr create --base main --head development ...`).
   - **Proibido** fazer `gh pr merge` ou deploy em produção sem aprovação explícita do Victor.

### 8. Testes no Browser, Prints e Entrega Final ao Victor
Sempre que a entrega tiver interface web, painel ou impacto visual:
1. Suba o servidor/app localmente em modo daemon (`run_command` com `IsDaemon: true`) ou use a URL de preview disponível.
2. Acione imediatamente o subagente **`browser`** (`invoke_subagent`, `TypeName: "browser"`, `Model: "flash"`) — nunca substitua a inspeção visual por `curl` — com um roteiro claro:
   - Navegar para todas as telas alteradas/novas.
   - Exercitar os fluxos principais (cliques, filtros, formulários, estados vazios/erro, responsividade).
   - Verificar ausência de erros no console e requisições HTTP com erro.
   - Capturar screenshots dos estados-chave.
3. Confira os arquivos listados no `BROWSER_HOST_FACTS`, copie-os para `<Artifact Directory Path>/` e gere um **Artifact de Entrega** contendo:
   - Prints embutidos (`![descrição](/caminho/absoluto.png)` ou carrossel ` ````carousel `).
   - Evidência literal dos comandos de `typecheck`/`lint`/`test`/`build` rodados após a consolidação.
   - Resumo da distribuição por provedor (`summary.providers_used`) mostrando a economia de cota.
   - **Link clicável do PR único para `main`** aguardando revisão/merge do Victor.
4. Se o projeto for puramente CLI/backend/lib sem UI, registre explicitamente na entrega final que não há superfície visual aplicável.
5. Registre aprendizados/decisões duráveis via `memory_write`.
