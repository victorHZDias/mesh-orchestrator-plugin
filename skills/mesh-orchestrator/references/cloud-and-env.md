# Uso no PC Local vs. Sessões na Nuvem

O `mesh_bridge.py` detecta automaticamente onde está rodando e escolhe o transporte ideal para falar com a sua malha Mesh.

---

## Modo 1: PC Local (padrão via `meshctl`)

Quando executado no seu PC sem `MESH_TASKAPI_TOKEN` definido:
1. O `mesh_bridge.py` usa o binário `$HOME/.local/bin/meshctl` (ou `meshctl` no `PATH`).
2. O wrapper `meshctl` abre automaticamente um túnel SSH efêmero até a VPS (`mesh-fb-taskapi`) usando `$HOME/.config/opencode/mesh-heimdall.env` e obtém o token em memória.
3. As regras de projetos são lidas tanto de `$HOME/Documentos/SecondBrain/Projetos/_mapa/mapa-projetos.md` quanto via `mesh_bridge.py projects`.
4. Os MCPs `mesh` e `mesh-memory` configurados em `~/.gemini/config/mcp_config.json` funcionam nativamente no Antigravity local.

---

## Modo 2: Sessões na Nuvem / Remotas (via HTTPS direto)

Em sessões na nuvem (ou qualquer máquina sem túnel SSH / sem `meshctl` instalado), configure as variáveis de ambiente abaixo na sessão:

```bash
export MESH_TASKAPI_TOKEN="<seu-MESH_TASKAPI_TOKEN-do-container-taskapi>"
export MESH_TASKAPI_URL="https://taskapi.vzdapplication.com"   # padrão automático quando TOKEN está setado
export MESH_ORIGIN_CHAT="painel:antigravity-cloud"
```

Com `MESH_TASKAPI_TOKEN` presente no ambiente:
- O `mesh_bridge.py` muda automaticamente para **HTTPS direto** contra `https://taskapi.vzdapplication.com` (não tenta abrir SSH nem exige `meshctl`).
- Todas as operações funcionam exatamente igual na nuvem:
  - `status` (`GET /agents`, `GET /backends`, `GET /tasks`)
  - `projects` (`GET /projects`)
  - `dispatch` (`POST /tasks` com rodízio de provedores, DAG e `--after`)
  - `watch` (`GET /tasks/{id}`)
  - `memory-search` (`POST /memorias/buscar`)
  - `control` (`POST /tasks/{id}/{cancel|pause|resume}`)

> **Segurança**: nunca commite `MESH_TASKAPI_TOKEN` no repositório do plugin nem em arquivos versionados. Forneça-o apenas via segredos/variáveis de ambiente da sessão na nuvem.

---

## Como instalar o plugin em uma nova máquina ou sessão na nuvem

Depois de publicar este repositório no GitHub (ex.: `victorHZDias/mesh-orchestrator-plugin`):

```bash
git clone https://github.com/victorHZDias/mesh-orchestrator-plugin.git ~/Projetos/mesh-orchestrator-plugin
~/Projetos/mesh-orchestrator-plugin/scripts/install-local.sh
```

Ou via CLI do Antigravity (quando disponível):

```bash
agy plugin install ~/Projetos/mesh-orchestrator-plugin
```
