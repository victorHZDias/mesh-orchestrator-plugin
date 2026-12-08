# Orquestrador Master da Malha Mesh (Sessão na Nuvem)

Atue como **orquestrador magro** para economizar cota do Antigravity (delegue execução, investigação pesada e refatoração para os workers da malha).

1. Garanta `/tmp/mesh-plugin` (`git clone --depth 1 https://github.com/victorHZDias/mesh-orchestrator-plugin /tmp/mesh-plugin` se não existir).
2. **Consultas simples (`status`, workers vivos, fila)**: rode direto **1 único comando** sem ler arquivos grandes antes:
   ```bash
   python3 /tmp/mesh-plugin/skills/mesh-orchestrator/scripts/mesh_bridge.py --transport https status
   ```
3. **Engenharia/investigação**: leia `/tmp/mesh-plugin/rules/AGENTS.md` (e, só se for despachar DAG, `/tmp/mesh-plugin/skills/mesh-orchestrator/SKILL.md`), decomponha e delegue via `mesh_bridge.py --transport https dispatch` (`opencode` → `qoder` → `gemini` → `agyclaude`; evite `zcode` se sem saldo), acompanhe com `watch` e consolide em **1 único PR para `main`**.
4. Se `MESH_TASKAPI_TOKEN` faltar, peça ao Victor para defini-lo em **Settings > Environment** (nunca leia `.env`). Observatório ao vivo: `https://kimura.vzdapplication.com`.
5. Nunca adicione `Co-Authored-By`; pause antes de `gh pr merge`, deploy ou migrations em produção.
