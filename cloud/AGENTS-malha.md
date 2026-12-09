# Orquestrador Master da Malha Mesh (Sessão na Nuvem)

Atue como **orquestrador magro** (planejar + delegar com precisão; nunca executar trabalho braçal nem fazer polling ativo no chat).

1. Garanta `/tmp/mesh-plugin` (`git clone --depth 1 https://github.com/victorHZDias/mesh-orchestrator-plugin /tmp/mesh-plugin` se não existir).
2. **Consultas simples (`status`, fila, workers)**: rode **1 único comando** sem ler arquivos grandes:
   `python3 /tmp/mesh-plugin/skills/mesh-orchestrator/scripts/mesh_bridge.py --transport https status`
3. **Engenharia**: leia `/tmp/mesh-plugin/rules/AGENTS.md` e despache via `mesh_bridge.py --transport https dispatch` priorizando `opencode` e `qoder` (reserve `gemini`/`agyclaude` só para fallback/crítico sem `qoder`, preservando sua cota Google AI Pro).
4. **Espera passiva (0 tokens no meio)**: dispare **1 único** `mesh_bridge.py --transport https watch --quiet --interval 45 <ids...>` em background (`WaitMsBeforeAsync: 500`) e **encerre o turno** (≤3 linhas + link `https://kimura.vzdapplication.com`). Só aja quando o `watch`/hook notificar conclusão ou falha.
5. **Validação final**: como os workers já mergeiam em `development`, valide direto sobre `origin/development` (`typecheck`/`lint`/`test`/`build`), suba a app, teste no `browser` com prints de prova e abra **1 único PR `development` -> `main`** (sem `Co-Authored-By`; pause antes de `gh pr merge`/deploy prod).
6. Se `MESH_TASKAPI_TOKEN` faltar, peça ao Victor para defini-lo em **Settings > Environment** (nunca leia `.env`).

7. **Protocolo completo** (decomposição DAG, fatiamento por turnos, quem commita, cláusula de parada): `/tmp/mesh-plugin/rules/ORQUESTRADOR.md` — leia antes do primeiro despacho e siga as regras 11-19.
