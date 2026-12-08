---
name: mesh-swarm-hybrid
description: >-
  Orquestração híbrida para o modo /swarm: combina workers nativos do Antigravity Swarm (para frentes locais, UI/browser e coordenação) com os workers da malha Mesh (opencode, zcode, qoder, gemini, agyclaude, shell) nos nós local e VPS para paralelismo máximo e economia de cota.
---

# Swarm Híbrido: Antigravity `/swarm` + Malha Mesh

Ative esta skill **sempre** que o usuário invocar `/swarm` ou pedir uma execução em enxame que também deva aproveitar os workers da malha Mesh.

> **Importante**: carregue também a skill `swarm_pane` (por ser o coordenador do `/swarm`) para manter o `plan.json` do Swarm UI atualizado. Nunca carregue `swarm_monitor` como coordenador.

---

## 1. Divisão Inteligente de Trabalho (Onde Roda Cada Frente)

Ao entrar em `/swarm`, divida as frentes ortogonais do objetivo entre **dois mundos complementares**:

1. **Workers Nativos do `/swarm` (Antigravity — 1 a 3 workers no máximo)**:
   - Use para frentes que realmente se beneficiam do workspace local em `workspace: "share"` ou de ferramentas exclusivas do Antigravity (ex.: inspeção/teste visual com subagente `browser`, ajustes rápidos interativos de UI, integração final de arquivos locais).
   - **Economia de cota no Antigravity**: prefira `model: "flash"` nos workers nativos para tarefas de implementação/verificação direta; reserve seu modelo padrão (ou `pro`) apenas para coordenação ou tarefas de alta complexidade.
2. **Worker Ponte da Malha (`mesh-dispatcher`, `model: "flash"`, `workspace: "inherit"`)**:
   - Em vez de gastar toda a cota do Antigravity abrindo 6–10 workers nativos, crie **1 worker ponte** chamado `mesh-dispatcher` no `/swarm`.
   - Ele recebe no `brief` o lote JSON completo das frentes que vão para a malha (backend, testes, migrations, refactors, docs, auditoria, PRs) com **rodízio entre provedores** (`opencode`, `zcode`, `qoder`, `gemini`, `agyclaude` e `shell`).
   - Ele despacha o lote via `mesh_bridge.py dispatch`, acompanha via `mesh_bridge.py watch`, e publica no board do `/swarm` o progresso e os resultados reais de cada frente da malha!

### Regra Prática de Divisão (Economia de 60–80% de Tokens)
- Pedido pequeno (1–2 frentes): `/swarm` nativo pode resolver direto, ou delegar 1 frente pesada para a malha via `mesh_bridge.py`.
- Pedido médio/grande (3–8+ frentes):
  - **1–2 frentes no `/swarm` nativo** (UI/browser/frente principal interativa).
  - **Restante das frentes na Malha Mesh** via `mesh-dispatcher`, distribuídas por tier entre `shell`, `opencode`, `zcode`, `qoder`, `gemini` e `agyclaude`.

---

## 2. Regra Anti-Colisão Entre `/swarm` e Malha Mesh

- Workers nativos (`workspace: "share"`) editam uma cópia de trabalho local do repositório no PC.
- Workers da malha editam worktrees isoladas (`.mesh/<id>`) e abrem PRs (ou branches `feat/...`, `fix/...`).
- **Regra dura**: uma frente nativa do `/swarm` e uma tarefa da malha **nunca** podem editar os mesmos arquivos em paralelo.
- Se uma frente nativa depender de uma entrega da malha (ex.: frontend no `/swarm` esperando endpoint criado na malha), deixe o `mesh-dispatcher` notificar no board quando o PR/ramo da malha estiver pronto antes de integrar, ou mova a frente dependente também para o DAG da malha com `depends_on`.

---

## 3. Passo a Passo do Coordenador no `/swarm` Híbrido

1. **Diagnostique a malha antes de montar o enxame**:
   ```bash
   python3 "${ANTIGRAVITY_PLUGINS_DIR:-$HOME/.gemini/config/plugins}/mesh-orchestrator/skills/mesh-orchestrator/scripts/mesh_bridge.py" status --format table
   ```
2. **Leia `swarm_pane`** e planeje as `threads` agrupadas por resultado (não por ferramenta), incluindo o `mesh-dispatcher` na thread correspondente às frentes delegadas à malha.
3. **Adicione os workers nativos** com `swarm action: "add"`:
   - Workers de código nativos: `workspace: "share"`, `model: "flash"` (ou omitir se precisar do modelo principal).
   - Worker ponte da malha:
     - `name`: `"mesh-dispatcher"`
     - `model`: `"flash"`
     - `workspace`: `"inherit"`
     - `brief`: deve conter o caminho do `mesh_bridge.py`, o JSON exato do lote (ou caminho do arquivo JSON em `scratch/`), instrução para validar com `--dry-run` se houver dúvida, disparar `dispatch`, rodar `watch` até o fim e reportar no board todos os `task_id`, status finais, `verify`, branches/PRs e falhas sem inventar nada.
4. **Atualize `<appData>/brain/<conversation-id>/.system_generated/swarm/plan.json`** logo após adicionar os workers (conforme `swarm_pane`).
5. **Coordene pelo board**:
   - Quando o `mesh-dispatcher` reportar conclusão ou falha de uma frente da malha, valide o impacto nas frentes nativas e atualize/encerre os workers nativos somente após consolidar e verificar tudo (`git diff`, testes, PRs).
   - Antes de `swarm action: "kill"` em qualquer worker nativo com `workspace: "share"`, certifique-se de que as alterações dele foram integradas/revisadas.
