# Mesh Master Orchestrator (Plugin Antigravity)

Plugin global do Antigravity para transformar qualquer sessão (**PC local** ou **nuvem/remota**) no **Orquestrador Master da Malha Mesh** do Victor — com quebra paralela máxima (DAG), execução híbrida em 4 planos, rodízio inteligente entre provedores para economizar cotas e integração ao modo `/swarm`.

## Arquitetura em 4 Planos

1. **Plano A — Sessão Antigravity**: triagem, planejamento, decomposição, coordenação, 1 frente rápida/local ou validação visual (`browser` subagent).
2. **Plano B — Nó `local` (PC)**: tarefas que exigem recursos locais (`~/.aws`, Terraform, SSH prod, Docker local) ou capacidade extra.
3. **Plano C — Nó `vps` (24/7)**: fan-out paralelo para backend, frontend, testes, refactors, docs, auditoria e PRs.
4. **Plano D — `shell` (0 tokens)**: verificações determinísticas (`typecheck`, `lint`, `test`, `build`, HTTP checks).

## Rodízio de Provedores (Economia de Cota)

O `mesh_bridge.py` distribui tarefas por tier entre os provedores vivos para evitar saturar uma única cota:

- `zero`: `shell` (0 tokens)
- `cheap`: `opencode` ↔ `zcode` ↔ `qoder`
- `balanced`: `opencode` ↔ `zcode` ↔ `qoder` ↔ `gemini`
- `deep`: `agyclaude` ↔ `gemini` ↔ `qoder` (segurança, migrations, arquitetura, revisão adversarial)
- `auto`: roteamento automático pelo Mission Control / Task API

Rajadas independentes no mesmo provedor recebem espaçamento automático (`--after 60s`, `120s`, ...) para evitar erros 429.

## Instalação Local (PC)

```bash
./scripts/install-local.sh
```

No PC, os MCPs `mesh` e `mesh-memory` ficam configurados em `~/.gemini/config/mcp_config.json` (fora deste plugin, mantendo este repositório 100% portável para a nuvem).

## Uso em Sessões na Nuvem / Remotas

1. Publique este repositório no GitHub (privado recomendado):
   ```bash
   gh repo create victorHZDias/mesh-orchestrator-plugin --private --source=. --push
   ```
2. Em qualquer ambiente remoto/nuvem, clone e instale:
   ```bash
   git clone https://github.com/victorHZDias/mesh-orchestrator-plugin.git ~/Projetos/mesh-orchestrator-plugin
   ~/Projetos/mesh-orchestrator-plugin/scripts/install-local.sh
   ```
3. Exporte as variáveis de ambiente na sessão na nuvem:
   ```bash
   export MESH_TASKAPI_TOKEN="<seu-MESH_TASKAPI_TOKEN>"
   export MESH_TASKAPI_URL="https://taskapi.vzdapplication.com"
   export MESH_ORIGIN_CHAT="painel:antigravity-cloud"
   ```

## Comandos Principais do `mesh_bridge.py`

```bash
BRIDGE="${ANTIGRAVITY_PLUGINS_DIR:-$HOME/.gemini/config/plugins}/mesh-orchestrator/skills/mesh-orchestrator/scripts/mesh_bridge.py"

python3 "$BRIDGE" status --format table
python3 "$BRIDGE" projects --search crm-salao
python3 "$BRIDGE" dispatch --file /tmp/lote.json --dry-run
python3 "$BRIDGE" dispatch --file /tmp/lote.json
python3 "$BRIDGE" watch <id1> <id2>
python3 "$BRIDGE" memory-search "crm-salao rls" --limite 5
```

## Testes

```bash
python3 -m unittest discover -s skills/mesh-orchestrator/scripts -p "test_*.py" -v
```
