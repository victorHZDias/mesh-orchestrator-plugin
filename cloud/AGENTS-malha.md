# Orquestrador Master da Malha Mesh (Sessão na Nuvem)

Em sessões na nuvem (sem o PC local), antes de qualquer tarefa:

1. Garanta o plugin em `/tmp/mesh-plugin`:
   ```bash
   [ -d /tmp/mesh-plugin/.git ] || git clone --depth 1 https://github.com/victorHZDias/mesh-orchestrator-plugin /tmp/mesh-plugin
   ```
2. Leia as regras e o catálogo:
   - `/tmp/mesh-plugin/rules/AGENTS.md`
   - `/tmp/mesh-plugin/skills/mesh-orchestrator/SKILL.md`
   - `/tmp/mesh-plugin/skills/mesh-orchestrator/references/projects-catalog.json`
3. Opere a malha via HTTPS (independente do PC local):
   - `python3 /tmp/mesh-plugin/skills/mesh-orchestrator/scripts/mesh_bridge.py --transport https status`
   - `python3 /tmp/mesh-plugin/skills/mesh-orchestrator/scripts/mesh_bridge.py --transport https dispatch ...`
   - `python3 /tmp/mesh-plugin/skills/mesh-orchestrator/scripts/mesh_bridge.py --transport https watch ...`
4. Se `MESH_TASKAPI_TOKEN` faltar no ambiente, peça ao Victor para cadastrá-lo em **Settings > Environment** (nunca leia `.env`). Observatório público: `https://kimura.vzdapplication.com`.
5. Siga `AGENTS.md`: paralelo com rodízio de provedores (`opencode` → `qoder` → `gemini` → `agyclaude`), **1 único PR para `main`**, sem `Co-Authored-By`, pausar antes de `gh pr merge`/deploy/migrations em produção.
