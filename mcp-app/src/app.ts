import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from '@modelcontextprotocol/ext-apps';

interface TaskItem {
  id: string;
  title: string;
  status: string;
  assignee: string;
  node: string;
  worker_instance: string;
  backend: string;
  provider: string;
  modelo_usado: string;
  project_id: string;
  origem?: string;
  chat_id?: string;
  progress: string;
  result_preview: string;
  cost_usd: number;
  updated_at: string;
}

interface OverviewData {
  transport: string;
  kpis: {
    workers_alive: number;
    workers_total: number;
    local_alive: number;
    vps_alive: number;
    running_count: number;
    todo_count: number;
    done_count: number;
    error_count: number;
    success_rate_pct: number;
    total_cost_usd: number;
  };
  backends_alive: string[];
  provider_distribution: Record<string, number>;
  tasks: TaskItem[];
}

const app = new App({ name: 'Observatorio da Malha', version: '1.0.0' }, {});

const uiState = {
  overview: null as OverviewData | null,
  recentLogs: [] as Record<string, unknown>[],
  tab: 'tasks' as 'tasks' | 'logs',
  filter: 'all' as 'all' | 'antigravity' | 'running' | 'error' | 'done',
  search: '',
  selectedTaskId: '',
  selectedDetail: null as { detail: Record<string, unknown>; events: Record<string, unknown>[] } | null,
  loading: false,
  error: '',
};

const RUNNING = new Set(['in_progress', 'running', 'claimed', 'todo', 'queued', 'pending', 'waiting']);
const ERRORS = new Set(['failed', 'error', 'blocked', 'rejected']);

function esc(val: unknown): string {
  return String(val ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function statusClass(st: string): string {
  const s = st.toLowerCase();
  if (s === 'done') return 'st-done';
  if (ERRORS.has(s)) return 'st-err';
  if (RUNNING.has(s)) return 'st-run';
  return 'st-info';
}

function fmtTime(iso: unknown): string {
  if (!iso) return '--:--';
  const d = new Date(String(iso));
  if (Number.isNaN(d.getTime())) return String(iso).slice(11, 16);
  return d.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
}

function fmtEtapa(etapa: unknown): string {
  if (!etapa) return '';
  if (typeof etapa === 'string') return etapa;
  if (typeof etapa === 'object') {
    const obj = etapa as Record<string, unknown>;
    return String(obj.rotulo || obj.nome || obj.camada || obj.id || '');
  }
  return String(etapa);
}

async function callJsonTool(name: string, args: Record<string, unknown>): Promise<unknown> {
  const res = await app.callServerTool({ name, arguments: args });
  if (res.structuredContent) return res.structuredContent;
  const firstText = res.content?.find((c) => c.type === 'text') as { text?: string } | undefined;
  if (firstText?.text) {
    return JSON.parse(firstText.text);
  }
  return {};
}

async function refreshOverview(): Promise<void> {
  uiState.loading = true;
  uiState.error = '';
  render();
  try {
    uiState.overview = (await callJsonTool('mesh_overview', { limit: 100 })) as OverviewData;
    if (uiState.tab === 'logs') {
      const logs = (await callJsonTool('mesh_recent_logs', { limit: 100, window: '1440' })) as {
        events?: Record<string, unknown>[];
      };
      uiState.recentLogs = logs.events ?? [];
    }
  } catch (err) {
    uiState.error = err instanceof Error ? err.message : String(err);
  } finally {
    uiState.loading = false;
    render();
  }
}

async function inspectTask(taskId: string): Promise<void> {
  uiState.selectedTaskId = taskId;
  uiState.selectedDetail = null;
  render();
  try {
    uiState.selectedDetail = (await callJsonTool('mesh_task_detail', {
      task_id: taskId,
      limit: 180,
    })) as { detail: Record<string, unknown>; events: Record<string, unknown>[] };
  } catch (err) {
    uiState.error = err instanceof Error ? err.message : String(err);
  }
  render();
}

async function controlTask(taskId: string, action: 'pause' | 'resume' | 'cancel'): Promise<void> {
  try {
    await callJsonTool('mesh_control_task', { task_id: taskId, action });
    await refreshOverview();
    if (uiState.selectedTaskId === taskId) {
      await inspectTask(taskId);
    }
  } catch (err) {
    uiState.error = err instanceof Error ? err.message : String(err);
    render();
  }
}

function render(): void {
  const root = document.getElementById('app');
  if (!root) return;

  const caps = app.getHostCapabilities();
  const canOpenLink = Boolean(caps?.openLinks);
  const canMessage = Boolean(caps?.message);
  const ov = uiState.overview;

  if (!ov && uiState.loading) {
    root.innerHTML = '<div class="empty">Carregando telemetria da malha...</div>';
    return;
  }

  const tasks = ov?.tasks ?? [];
  const q = uiState.search.trim().toLowerCase();
  const filteredTasks = tasks.filter((t) => {
    if (uiState.filter === 'antigravity' && t.origem !== 'antigravity') return false;
    if (uiState.filter === 'running' && !RUNNING.has(t.status)) return false;
    if (uiState.filter === 'error' && !ERRORS.has(t.status)) return false;
    if (uiState.filter === 'done' && t.status !== 'done') return false;
    if (q) {
      const hay = `${t.id} ${t.title} ${t.project_id} ${t.assignee} ${t.modelo_usado} ${t.backend} ${t.progress}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const antigravityCount = tasks.filter((t) => t.origem === 'antigravity').length;
  const provEntries = Object.entries(ov?.provider_distribution ?? {}).slice(0, 6);

  const detail = uiState.selectedDetail?.detail;
  const detailEvents = uiState.selectedDetail?.events ?? [];
  const detailStatus = String(detail?.status ?? '').toLowerCase();
  const isDetailActive = RUNNING.has(detailStatus);

  root.innerHTML = `
    <div class="header row between">
      <div>
        <div class="title">Observatório da Malha</div>
        <div class="sub">${ov ? `transporte: ${esc(ov.transport)} · amostra: ${tasks.length} tasks` : 'conectando...'}</div>
      </div>
      <div class="row">
        <button id="btn-refresh" class="primary">${uiState.loading ? 'Atualizando...' : 'Atualizar'}</button>
        ${canOpenLink ? '<button id="btn-web">Abrir na Web ↗</button>' : ''}
      </div>
    </div>

    ${uiState.error ? `<div class="card" style="border-color:var(--err);color:var(--err);">Erro: ${esc(uiState.error)}</div>` : ''}

    ${ov ? `
      <div class="kpis">
        <div class="kpi">
          <div class="kpi-l">Workers Vivos</div>
          <div class="kpi-v">${ov.kpis.workers_alive}/${ov.kpis.workers_total}</div>
          <div class="kpi-s">local ${ov.kpis.local_alive} · vps ${ov.kpis.vps_alive}</div>
        </div>
        <div class="kpi">
          <div class="kpi-l">Rodando / Fila</div>
          <div class="kpi-v" style="color:var(--warn)">${ov.kpis.running_count + ov.kpis.todo_count}</div>
          <div class="kpi-s">rodando ${ov.kpis.running_count} · fila ${ov.kpis.todo_count}</div>
        </div>
        <div class="kpi">
          <div class="kpi-l">Finalizadas</div>
          <div class="kpi-v" style="color:var(--ok)">${ov.kpis.done_count}</div>
          <div class="kpi-s">sucesso ${ov.kpis.success_rate_pct}%</div>
        </div>
        <div class="kpi">
          <div class="kpi-l">Erros / Bloqueios</div>
          <div class="kpi-v" style="color:var(--err)">${ov.kpis.error_count}</div>
          <div class="kpi-s">custo $${Number(ov.kpis.total_cost_usd || 0).toFixed(3)}</div>
        </div>
      </div>

      <div class="card">
        <div class="row between" style="margin-bottom:6px;">
          <span class="kpi-l">Distribuição por Provedor (Cota)</span>
          <span class="sub">vivos: ${(ov.backends_alive ?? []).map(esc).join(', ')}</span>
        </div>
        <div class="row">
          ${provEntries.map(([p, c]) => `<span class="prov-bar"><strong>${esc(p)}</strong> ${c}</span>`).join('')}
        </div>
      </div>
    ` : ''}

    <div class="row between" style="margin-bottom:10px;">
      <div class="row">
        <button id="tab-tasks" class="${uiState.tab === 'tasks' ? 'primary' : ''}">Tasks</button>
        <button id="tab-logs" class="${uiState.tab === 'logs' ? 'primary' : ''}">Logs Globais</button>
      </div>
      <input type="search" id="search-box" value="${esc(uiState.search)}" placeholder="Buscar ID, título, projeto, motor..." />
    </div>

    ${uiState.tab === 'tasks' ? `
      <div class="row" style="margin-bottom:10px;">
        <span class="pill ${uiState.filter === 'all' ? 'active' : ''}" data-filter="all">Todas (${tasks.length})</span>
        <span class="pill ${uiState.filter === 'antigravity' ? 'active' : ''}" data-filter="antigravity">Antigravity (${antigravityCount})</span>
        <span class="pill ${uiState.filter === 'running' ? 'active' : ''}" data-filter="running">Ativas</span>
        <span class="pill ${uiState.filter === 'error' ? 'active' : ''}" data-filter="error">Erros/Bloqueios</span>
        <span class="pill ${uiState.filter === 'done' ? 'active' : ''}" data-filter="done">Concluídas</span>
      </div>
    ` : ''}

    ${uiState.selectedTaskId ? `
      <div class="detail-box">
        <div class="row between">
          <div>
            <span class="st ${statusClass(detailStatus || 'info')}">${esc(detailStatus || 'carregando')}</span>
            <strong class="mono" style="margin-left:6px;color:var(--accent);">${esc(uiState.selectedTaskId)}</strong>
          </div>
          <div class="row">
            ${isDetailActive ? `<button id="btn-pause">Pausar</button><button id="btn-cancel" class="danger">Cancelar</button>` : ''}
            ${detailStatus === 'paused' || detailStatus === 'blocked' ? `<button id="btn-resume" class="primary">Retomar</button>` : ''}
            ${canMessage ? `<button id="btn-ask-chat" class="primary">Enviar ao Chat</button>` : ''}
            <button id="btn-close-detail">Fechar</button>
          </div>
        </div>
        <div style="margin-top:6px;font-weight:700;">${esc(detail?.title ?? 'Carregando detalhes...')}</div>
        <div class="sub" style="margin-top:3px;">
          especialista: ${esc(detail?.assignee ?? '-')} · nó: ${esc(detail?.owner_node || detail?.node || '-')} · modelo: ${esc(detail?.modelo_usado || detail?.backend || '-')}
        </div>
        ${detail?.result ? `<pre>${esc(String(detail.result).slice(0, 2000))}</pre>` : ''}
        <div class="kpi-l" style="margin-top:8px;">Logs da Task (${detailEvents.length})</div>
        <pre>${detailEvents.length ? detailEvents.slice(-60).map((ev) => {
          const et = fmtEtapa(ev.etapa);
          return `[${fmtTime(ev.ts)}] (${ev.type ?? '-'}${ev.name ? `/${ev.name}` : ''}${et ? ` · ${et}` : ''}) ${ev.text || ev.summary || ''}`;
        }).join('\n') : 'Sem eventos registrados para esta task.'}</pre>
      </div>
    ` : ''}

    ${uiState.tab === 'tasks' ? `
      <div>
        ${filteredTasks.length ? filteredTasks.slice(0, 50).map((t) => `
          <div class="task-item" data-task-id="${esc(t.id)}">
            <div class="row between">
              <div class="row">
                <span class="st ${statusClass(t.status)}">${esc(t.status)}</span>
                ${t.origem === 'antigravity' ? '<span class="st st-info">AGY</span>' : ''}
                <span class="mono" style="font-size:11px;color:var(--accent);">${esc(t.id)}</span>
              </div>
              <span class="sub">${esc(t.node)} · ${esc(t.modelo_usado || t.backend || t.provider)}</span>
            </div>
            <div style="font-weight:600;margin-top:4px;">${esc(t.title)}</div>
            <div class="sub" style="margin-top:2px;">
              ${t.project_id ? `[${esc(t.project_id)}] ` : ''}${esc(t.assignee)} · ${esc(fmtTime(t.updated_at))} ${t.progress ? `· ${esc(t.progress).slice(0, 90)}` : ''}
            </div>
          </div>
        `).join('') : '<div class="empty">Nenhuma task encontrada para os filtros atuais.</div>'}
      </div>
    ` : `
      <div class="card">
        <pre style="max-height:460px;margin-top:0;">${uiState.recentLogs.length ? uiState.recentLogs.map((ev) => {
          return `[${fmtTime(ev.ts)}] ${ev.no || '-'}/${ev.agente || '-'} (${ev.task_id || '-'}) ${ev.name ? `[${ev.name}] ` : ''}${ev.summary || ev.text || ''}`;
        }).join('\n') : 'Nenhum evento recente na janela de 24h.'}</pre>
      </div>
    `}
  `;

  document.getElementById('btn-refresh')?.addEventListener('click', () => void refreshOverview());
  document.getElementById('btn-web')?.addEventListener('click', () => {
    void app.openLink({ url: 'https://kimura.vzdapplication.com' });
  });
  document.getElementById('tab-tasks')?.addEventListener('click', () => {
    uiState.tab = 'tasks';
    render();
  });
  document.getElementById('tab-logs')?.addEventListener('click', async () => {
    uiState.tab = 'logs';
    render();
    try {
      const logs = (await callJsonTool('mesh_recent_logs', { limit: 120, window: '1440' })) as {
        events?: Record<string, unknown>[];
      };
      uiState.recentLogs = logs.events ?? [];
    } catch (err) {
      uiState.error = err instanceof Error ? err.message : String(err);
    }
    render();
  });
  document.getElementById('search-box')?.addEventListener('input', (e) => {
    uiState.search = (e.target as HTMLInputElement).value;
    render();
  });
  document.querySelectorAll('[data-filter]').forEach((el) => {
    el.addEventListener('click', () => {
      uiState.filter = (el.getAttribute('data-filter') || 'all') as typeof uiState.filter;
      render();
    });
  });
  document.querySelectorAll('[data-task-id]').forEach((el) => {
    el.addEventListener('click', () => {
      const id = el.getAttribute('data-task-id');
      if (id) void inspectTask(id);
    });
  });
  document.getElementById('btn-close-detail')?.addEventListener('click', () => {
    uiState.selectedTaskId = '';
    uiState.selectedDetail = null;
    render();
  });
  document.getElementById('btn-pause')?.addEventListener('click', () => {
    if (uiState.selectedTaskId) void controlTask(uiState.selectedTaskId, 'pause');
  });
  document.getElementById('btn-resume')?.addEventListener('click', () => {
    if (uiState.selectedTaskId) void controlTask(uiState.selectedTaskId, 'resume');
  });
  document.getElementById('btn-cancel')?.addEventListener('click', () => {
    if (uiState.selectedTaskId) void controlTask(uiState.selectedTaskId, 'cancel');
  });
  document.getElementById('btn-ask-chat')?.addEventListener('click', () => {
    if (!uiState.selectedTaskId) return;
    const title = String(detail?.title ?? '');
    void app.sendMessage({
      role: 'user',
      content: [
        {
          type: 'text',
          text: `Verifique a tarefa ${uiState.selectedTaskId} (${title}) na malha: status atual "${detailStatus}".`,
        },
      ],
    });
  });
}

// Registrar handlers antes de conectar ao host
app.ontoolinput = ({ arguments: args }) => {
  const f = typeof args?.filter === 'string' ? args.filter : '';
  if (f === 'antigravity' || f === 'running' || f === 'error' || f === 'done') {
    uiState.filter = f;
  }
  uiState.loading = true;
  render();
};

app.ontoolresult = (result) => {
  uiState.loading = false;
  if (result.structuredContent) {
    uiState.overview = result.structuredContent as unknown as OverviewData;
  }
  render();
};

app.onhostcontextchanged = (ctx) => {
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
};

async function boot(): Promise<void> {
  await app.connect();
  const ctx = app.getHostContext();
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
  if (!uiState.overview) {
    await refreshOverview();
  } else {
    render();
  }
}

void boot();
