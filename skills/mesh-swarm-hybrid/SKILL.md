---
name: mesh-swarm-hybrid
description: >-
  Orquestração híbrida para o modo /swarm: combina workers nativos do Antigravity Swarm (para frentes locais, UI/browser e coordenação) com os workers da malha Mesh (opencode, zcode, qoder, gemini, agyclaude, shell) nos nós local e VPS para paralelismo máximo, economia de cota, consolidação em PR único para main e QA com prints.
---

# Swarm Híbrido: Antigravity `/swarm` + Malha Mesh

Ative esta skill **sempre** que o usuário invocar `/swarm` ou pedir uma execução em enxame que também deva aproveitar os workers da malha Mesh.

> **Importante**: carregue também a skill `swarm_pane` (por ser o coordenador do `/swarm`) para manter o `plan.json` do Swarm UI atualizado. Nunca carregue `swarm_monitor` como coordenador.

---

## 1. Divisão Inteligente de Trabalho (Onde Roda Cada Frente)

Ao entrar em `/swarm`, divida as frentes ortogonais do objetivo entre **dois mundos complementares**:

1. **Workers Nativos do `/swarm` (Antigravity — 1 a 3 workers no máximo)**:
   - Use para frentes que realmente se beneficiam do workspace local em `workspace: "share"` ou de ferramentas exclusivas do Antigravity (ex.: inspeção/teste visual com subagente `browser`, ajustes rápidos interativos de UI, integração final em PR único).
   - **Economia de cota no Antigravity**: prefira `model: "flash"` nos workers nativos para tarefas de implementação/verificação direta; reserve seu modelo padrão (ou `pro`) para coordenação ou tarefas de alta complexidade.
2. **Worker Ponte da Malha (`mesh-dispatcher`, `model: "flash"`, `workspace: "inherit"`)**:
   - Em vez de gastar toda a cota do Antigravity abrindo 6–10 workers nativos, crie **1 worker ponte** chamado `mesh-dispatcher` no `/swarm`.
   - Ele recebe no `brief` o lote JSON completo das frentes que vão para a malha (backend, testes, migrations, refactors, docs, auditoria) com **rodízio entre provedores** (`opencode`, `zcode`, `qoder`, `gemini`, `agyclaude` e `shell`) e instrução para **não abrir PRs individuais fragmentados**.
   - Ele despacha o lote via `mesh_bridge.py dispatch`, acompanha via `mesh_bridge.py watch` até o fim, e posta no board do `/swarm` os IDs, status finais, falhas (`failed_ids`) e branches/commits produzidos.

### Regra Prática de Divisão (Economia de 60–80% de Tokens)
- Pedido pequeno (1–2 frentes): `/swarm` nativo resolve direto ou delega 1 frente pesada para a malha via `mesh_bridge.py`.
- Pedido médio/grande (3–8+ frentes):
  - **1–2 frentes no `/swarm` nativo** (UI/browser/integração).
  - **Restante das frentes na Malha Mesh** via `mesh-dispatcher`, distribuídas por tier entre `shell`, `opencode`, `zcode`, `qoder`, `gemini` e `agyclaude`.

---

## 2. Regra Anti-Colisão Entre `/swarm` e Malha Mesh

- Workers nativos (`workspace: "share"`) editam uma cópia local do repositório no PC.
- Workers da malha editam worktrees isoladas (`.mesh/<id>`).
- **Regra dura**: uma frente nativa do `/swarm` e uma tarefa da malha **nunca** podem editar os mesmos arquivos em paralelo.

---

## 3. Passo a Passo do Coordenador no `/swarm` Híbrido

1. **Diagnostique a malha antes de montar o enxame**:
   ```bash
   python3 "${ANTIGRAVITY_PLUGINS_DIR:-$HOME/.gemini/config/plugins}/mesh-orchestrator/skills/mesh-orchestrator/scripts/mesh_bridge.py" status --format table
   ```
2. **Leia `swarm_pane`** e planeje as `threads` agrupadas por resultado, incluindo o `mesh-dispatcher` na thread correspondente às frentes delegadas à malha.
3. **Adicione os workers nativos** com `swarm action: "add"`:
   - Workers de código nativos: `workspace: "share"`, `model: "flash"`.
   - Worker ponte da malha (`mesh-dispatcher`): `model: "flash"`, `workspace: "inherit"`, com JSON do lote e ordem de rodar `dispatch` -> `watch` -> reportar `summary` no board.
4. **Atualize `<appData>/brain/<conversation-id>/.system_generated/swarm/plan.json`** logo após adicionar os workers (conforme `swarm_pane`).

---

## 4. Consolidação Final, PR Único para `main` e QA Visual com Prints

1. **Recuperação de falhas**: se o `mesh-dispatcher` reportar `failed_ids`, escale a tarefa com falha para o próximo tier (`cheap` -> `balanced` -> `deep`) até todas as frentes concluírem.
2. **Consolidação em PR único para `main`**:
   - Reúna os commits dos workers nativos (`workspace: "share"`) e os commits/branches entregues pelos workers da malha em **um único ramo limpo** nascido de `origin/main` (`feat/<slug>` ou `fix/<slug>`).
   - Valide `git log --oneline HEAD..origin/main` (deve ser 0) e rode `typecheck`, `lint`, `test` e `build` no código integrado.
   - Abra **UM único PR para `main`** (`meshctl pr abrir --base main` ou `gh pr create --base main`) — nunca faça `gh pr merge` sem confirmação do Victor.
3. **Testes no Browser e Prints**:
   - Para qualquer mudança visual/web, rode validação real com o subagente **`browser`** (`Model: "flash"`), testando os fluxos principais sem erros de console/HTTP.
   - Flag screenshots na timeline do Swarm UI (`Screenshot: <path> | <descrição>`) conforme `swarm_pane` **e** copie os prints confirmados por `BROWSER_HOST_FACTS` para `<Artifact Directory Path>/` para entregá-los no relatório final junto com o link do PR único para `main`.
4. **Encerramento limpo**: só dê `swarm action: "kill"` nos workers nativos após integrar e validar o código deles.
