# Mesh Master Orchestrator (Plugin Antigravity)

Plugin global do Antigravity para transformar qualquer sessão (**PC local** ou **nuvem/remota**) no **Orquestrador Master da Malha Mesh** do Victor — com quebra paralela máxima (DAG), execução híbrida em 4 planos, rodízio inteligente entre provedores para economizar cotas, integração ao `/swarm`, consolidação em **PR único para `main`**, QA no browser com prints e **painel web local de telemetria**.

## Ciclo Fim-a-Fim

1. **Diagnóstico & Quebra DAG**: verifica workers vivos (`local` + `vps`), catálogo e memória semântica; fatia o pedido em frentes ortogonais.
2. **Despacho com Rodízio de Provedores**: `shell` (0 tokens) → `opencode` ↔ `zcode` ↔ `qoder` → `gemini` → `agyclaude`, com espaçamento `--after` e fallback em HTTP `503`.
3. **Acompanhamento Ativo**: `mesh_bridge.py watch` monitora todas as frentes até conclusão e identifica falhas (`summary.failed_ids`) para re-roteamento/escalada.
4. **Consolidação em PR Único para `main`**: integra todas as entregas num único ramo atualizado a partir de `origin/main` (`HEAD..origin/main == 0`), roda `typecheck`/`lint`/`test`/`build` e abre **1 PR para `main`** (sem merge automático).
5. **QA no Browser + Prints**: testa as telas alteradas via subagente `browser`, captura screenshots e entrega os prints junto com o link do PR.

## Painel de Monitoramento (`mesh-panel`)

Inicie o painel em `http://127.0.0.1:8787`:

```bash
mesh-panel
# ou com porta customizada:
mesh-panel --host 127.0.0.1 --port 8787
```

O painel mostra:
- **Workers vivos** (`local` e `vps`), heartbeats, latência e tarefas por worker (clique para filtrar).
- **KPIs e Cota por Provedor** (`opencode`, `qoder`, `zcode`, `gemini`, `agyclaude`, `shell`).
- **Todas as Tasks** com filtros rápidos (`Em andamento`, `Finalizadas`, `Erros / Falhas`, `Canceladas`), busca e controles (`Pausar`, `Retomar`, `Cancelar`).
- **Logs Globais ao Vivo** (`/stream/recent`) e **Logs Detalhados por Task** (`/tasks/{id}/stream`) no drawer lateral.
- Funciona no **PC local** (túnel SSH persistente automático usando `~/.config/opencode/mesh-heimdall.env`) e na **nuvem** (HTTPS direto quando `MESH_TASKAPI_TOKEN` está definido).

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

## Testes

```bash
python3 -m unittest discover -s skills/mesh-orchestrator/scripts -p "test_*.py" -v
python3 -m unittest discover -s dashboard -p "test_*.py" -v
```
