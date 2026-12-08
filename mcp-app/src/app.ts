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

interface ProjectCatalogItem {
  id: string;
  nome: string;
  grupo: string;
  cliente: string;
  repo: string;
  repo_url: string;
  caminho_local: string;
  tronco: string;
  stack: string;
  producao: string;
}

interface ProjectsCatalogPayload {
  groups: string[];
  projects: ProjectCatalogItem[];
}

const app = new App({ name: 'Observatorio da Malha', version: '1.1.0' }, {});

const uiState = {
  overview: null as OverviewData | null,
  projectsCatalog: null as ProjectsCatalogPayload | null,
  recentLogs: [] as Record<string, unknown>[],
  tab: 'tasks' as 'tasks' | 'projects' | 'logs',
  filter: 'all' as 'all' | 'antigravity' | 'running' | 'error' | 'done',
  projectGroup: 'Todos',
  search: '',
  selectedTaskId: '',
  selectedDetail: null as { detail: Record<string, unknown>; events: Record<string, unknown>[] } | null,
  loading: false,
  refreshInFlight: false,
  autoRefresh: true,
  lastUpdatedAt: '',
  error: '',
};

const RUNNING = new Set(['in_progress', 'running', 'claimed', 'todo', 'queued', 'pending', 'waiting']);
const ERRORS = new Set(['failed', 'error', 'blocked', 'rejected']);

let refreshTimer: number | null = null;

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

function fmtNowClock(): string {
  return new Date().toLocaleTimeString('pt-BR', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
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

function currentIntervalMs(): number {
  const k = uiState.overview?.kpis;
  const activeQueue = (k?.running_count ?? 0) + (k?.todo_count ?? 0) > 0;
  const detailStatus = String(uiState.selectedDetail?.detail?.status ?? '').toLowerCase();
  const activeDetail = Boolean(uiState.selectedTaskId && RUNNING.has(detailStatus));
  return activeQueue || activeDetail ? 5000 : 12000;
}

function scheduleNextRefresh(): void {
  if (refreshTimer !== null) {
    window.clearTimeout(refreshTimer);
    refreshTimer = null;
  }
  if (!uiState.autoRefresh || typeof document !== 'undefined' && document.hidden) {
    return;
  }
  refreshTimer = window.setTimeout(() => {
    void refreshOverview({ silent: true });
  }, currentIntervalMs());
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

async function loadProjectsCatalog(): Promise<void> {
  try {
    uiState.projectsCatalog = (await callJsonTool('mesh_projects', {})) as ProjectsCatalogPayload;
  } catch (err) {
    uiState.error = err instanceof Error ? err.message : String(err);
  }
}

async function refreshOverview(opts: { silent?: boolean } = {}): Promise<void> {
  if (uiState.refreshInFlight) return;
  const silent = Boolean(opts.silent && uiState.overview);
  uiState.refreshInFlight = true;
  if (!silent) {
    uiState.loading = true;
    uiState.error = '';
    render();
  }
  try {
    uiState.overview = (await callJsonTool('mesh_overview', { limit: 100 })) as OverviewData;
    uiState.lastUpdatedAt = fmtNowClock();

    if (uiState.selectedTaskId) {
      try {
        uiState.selectedDetail = (await callJsonTool('mesh_task_detail', {
          task_id: uiState.selectedTaskId,
          limit: 180,
        })) as { detail: Record<string, unknown>; events: Record<string, unknown>[] };
      } catch {
        // Mantem detalhe atual caso um poll de detalhe falhe pontualmente
      }
    }

    if (uiState.tab === 'logs') {
      const logs = (await callJsonTool('mesh_recent_logs', { limit: 100, window: '1440' })) as {
        events?: Record<string, unknown>[];
      };
      uiState.recentLogs = logs.events ?? [];
    } else if (uiState.tab === 'projects' && (!uiState.projectsCatalog || !silent)) {
      await loadProjectsCatalog();
    }

    if (silent) uiState.error = '';
  } catch (err) {
    uiState.error = err instanceof Error ? err.message : String(err);
  } finally {
    uiState.refreshInFlight = false;
    uiState.loading = false;
    render();
    scheduleNextRefresh();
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
  scheduleNextRefresh();
}

async function controlTask(taskId: string, action: 'pause' | 'resume' | 'cancel'): Promise<void> {
  try {
    await callJsonTool('mesh_control_task', { task_id: taskId, action });
    await refreshOverview({ silent: true });
    if (uiState.selectedTaskId === taskId) {
      await inspectTask(taskId);
    }
  } catch (err) {
    uiState.error = err instanceof Error ? err.message : String(err);
    render();
  }
}

function captureTransientDomState(): {
  searchFocused: boolean;
  selStart: number | null;
  selEnd: number | null;
  logStates: Map<string, { scrollTop: number; wasAtBottom: boolean }>;
} {
  const activeEl = document.activeElement as HTMLInputElement | null;
  const searchFocused = Boolean(activeEl && activeEl.id === 'search-box');
  const selStart = searchFocused ? activeEl?.selectionStart ?? null : null;
  const selEnd = searchFocused ? activeEl?.selectionEnd ?? null : null;

  const logStates = new Map<string, { scrollTop: number; wasAtBottom: boolean }>();
  document.querySelectorAll<HTMLElement>('pre.log-viewer[data-log-key]').forEach((el) => {
    const key = el.getAttribute('data-log-key') || '';
    const wasAtBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
    logStates.set(key, { scrollTop: el.scrollTop, wasAtBottom });
  });

  return { searchFocused, selStart, selEnd, logStates };
}

function restoreTransientDomState(snap: ReturnType<typeof captureTransientDomState>): void {
  if (snap.searchFocused) {
    const box = document.getElementById('search-box') as HTMLInputElement | null;
    if (box) {
      box.focus();
      if (snap.selStart !== null && snap.selEnd !== null) {
        try {
          box.setSelectionRange(snap.selStart, snap.selEnd);
        } catch {
          // Ignora se input nao suportar selection range
        }
      }
    }
  }
  document.querySelectorAll<HTMLElement>('pre.log-viewer[data-log-key]').forEach((el) => {
    const key = el.getAttribute('data-log-key') || '';
    const prev = snap.logStates.get(key);
    if (!prev) {
      if (key.startsWith('task:')) el.scrollTop = el.scrollHeight;
      return;
    }
    if (prev.wasAtBottom) el.scrollTop = el.scrollHeight;
    else el.scrollTop = prev.scrollTop;
  });
}

function render(): void {
  const root = document.getElementById('app');
  if (!root) return;

  const snap = captureTransientDomState();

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

  const taskStatsByProject = new Map<string, { total: number; active: number; err: number }>();
  for (const t of tasks) {
    const pid = (t.project_id || '').trim();
    if (!pid) continue;
    const cur = taskStatsByProject.get(pid) ?? { total: 0, active: 0, err: 0 };
    cur.total += 1;
    if (RUNNING.has(t.status)) cur.active += 1;
    if (ERRORS.has(t.status)) cur.err += 1;
    taskStatsByProject.set(pid, cur);
  }

  const allProjects = uiState.projectsCatalog?.projects ?? [];
  const projectGroups = ['Todos', ...(uiState.projectsCatalog?.groups ?? ['Pessoal', 'IG Educação', 'Podium Educação'])];
  const filteredProjects = allProjects.filter((p) => {
    if (uiState.projectGroup !== 'Todos' && p.grupo !== uiState.projectGroup) return false;
    if (q) {
      const hay = `${p.id} ${p.nome} ${p.cliente} ${p.repo} ${p.stack} ${p.grupo}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const detail = uiState.selectedDetail?.detail;
  const detailEvents = uiState.selectedDetail?.events ?? [];
  const detailStatus = String(detail?.status ?? '').toLowerCase();
  const isDetailActive = RUNNING.has(detailStatus);
  const autoSecs = Math.round(currentIntervalMs() / 1000);

  root.innerHTML = `
    <div class="header row between">
      <div>
        <div class="title">Observatório da Malha</div>
        <div class="sub">${
          ov
            ? `transporte: ${esc(ov.transport)} · amostra: ${tasks.length} tasks${uiState.lastUpdatedAt ? ` · atualizado ${esc(uiState.lastUpdatedAt)}` : ''}`
            : 'conectando...'
        }</div>
      </div>
      <div class="row">
        <button id="btn-auto" class="${uiState.autoRefresh ? 'primary' : ''}" title="Alternar atualização automática">
          ${uiState.autoRefresh ? `<span class="live-dot"></span>Auto ${autoSecs}s` : 'Auto: Pausado'}
        </button>
        <button id="btn-refresh">${uiState.refreshInFlight ? 'Atualizando...' : 'Atualizar'}</button>
        ${canOpenLink ? '<button id="btn-web">Web ↗</button>' : ''}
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
        <button id="tab-projects" class="${uiState.tab === 'projects' ? 'primary' : ''}">Projetos${allProjects.length ? ` (${allProjects.length})` : ''}</button>
        <button id="tab-logs" class="${uiState.tab === 'logs' ? 'primary' : ''}">Logs Globais</button>
      </div>
      <input type="search" id="search-box" value="${esc(uiState.search)}" placeholder="${uiState.tab === 'projects' ? 'Buscar projeto, cliente, repo...' : 'Buscar ID, título, projeto, motor...'}" />
    </div>

    ${uiState.tab === 'tasks' ? `
      <div class="row" style="margin-bottom:10px;">
        <span class="pill ${uiState.filter === 'all' ? 'active' : ''}" data-filter="all">Todas (${tasks.length})</span>
        <span class="pill ${uiState.filter === 'antigravity' ? 'active' : ''}" data-filter="antigravity">Antigravity (${antigravityCount})</span>
        <span class="pill ${uiState.filter === 'running' ? 'active' : ''}" data-filter="running">Ativas</span>
        <span class="pill ${uiState.filter === 'error' ? 'active' : ''}" data-filter="error">Erros/Bloqueios</span>
        <span class="pill ${uiState.filter === 'done' ? 'active' : ''}" data-filter="done">Concluídas</span>
      </div>
    ` : uiState.tab === 'projects' ? `
      <div class="row" style="margin-bottom:10px;">
        ${projectGroups.map((g) => `<span class="pill ${uiState.projectGroup === g ? 'active' : ''}" data-proj-group="${esc(g)}">${esc(g)}</span>`).join('')}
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
        <pre class="log-viewer" data-log-key="task:${esc(uiState.selectedTaskId)}">${detailEvents.length ? detailEvents.slice(-60).map((ev) => {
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
    ` : uiState.tab === 'projects' ? `
      <div>
        ${!uiState.projectsCatalog ? '<div class="empty">Carregando catálogo de projetos...</div>' :
          filteredProjects.length ? filteredProjects.map((p) => {
            const st = taskStatsByProject.get(p.id);
            return `
              <div class="proj-card">
                <div class="row between">
                  <div style="font-weight:700;">${esc(p.nome)}</div>
                  <div class="row" style="gap:4px;">
                    <span class="st st-info">${esc(p.grupo)}</span>
                    ${p.tronco ? `<span class="st">${esc(p.tronco)}</span>` : ''}
                  </div>
                </div>
                <div class="sub" style="margin-top:3px;">
                  ${esc(p.id)}${p.repo ? ` · ${esc(p.repo)}` : ''}${p.stack ? ` · ${esc(p.stack)}` : ''}
                </div>
                ${st ? `<div class="sub" style="margin-top:2px;">amostra: ${st.total} tasks${st.active ? ` · <span style="color:var(--warn)">${st.active} ativas</span>` : ''}${st.err ? ` · <span style="color:var(--err)">${st.err} erros</span>` : ''}</div>` : ''}
                <div class="row" style="margin-top:8px;">
                  ${canMessage ? `<button class="primary" data-proj-chat="${esc(p.id)}">Pedir no Chat</button>` : ''}
                  <button data-proj-tasks="${esc(p.id)}">Ver Tasks</button>
                  ${canOpenLink && p.repo_url ? `<button data-open-url="${esc(p.repo_url)}">GitHub ↗</button>` : ''}
                  ${canOpenLink && p.producao ? `<button data-open-url="${esc(p.producao)}">Prod ↗</button>` : ''}
                </div>
              </div>
            `;
          }).join('') : '<div class="empty">Nenhum projeto encontrado para esse filtro.</div>'}
      </div>
    ` : `
      <div class="card">
        <pre class="log-viewer" data-log-key="global" style="max-height:460px;margin-top:0;">${uiState.recentLogs.length ? uiState.recentLogs.map((ev) => {
          return `[${fmtTime(ev.ts)}] ${ev.no || '-'}/${ev.agente || '-'} (${ev.task_id || '-'}) ${ev.name ? `[${ev.name}] ` : ''}${ev.summary || ev.text || ''}`;
        }).join('\n') : 'Nenhum evento recente na janela de 24h.'}</pre>
      </div>
    `}
  `;

  document.getElementById('btn-auto')?.addEventListener('click', () => {
    uiState.autoRefresh = !uiState.autoRefresh;
    render();
    scheduleNextRefresh();
  });
  document.getElementById('btn-refresh')?.addEventListener('click', () => void refreshOverview());
  document.getElementById('btn-web')?.addEventListener('click', () => {
    void app.openLink({ url: 'https://kimura.vzdapplication.com' });
  });
  document.getElementById('tab-tasks')?.addEventListener('click', () => {
    uiState.tab = 'tasks';
    render();
  });
  document.getElementById('tab-projects')?.addEventListener('click', async () => {
    uiState.tab = 'projects';
    render();
    if (!uiState.projectsCatalog) {
      await loadProjectsCatalog();
      render();
    }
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
  document.querySelectorAll('[data-proj-group]').forEach((el) => {
    el.addEventListener('click', () => {
      uiState.projectGroup = el.getAttribute('data-proj-group') || 'Todos';
      render();
    });
  });
  document.querySelectorAll('[data-proj-chat]').forEach((el) => {
    el.addEventListener('click', () => {
      const pid = el.getAttribute('data-proj-chat');
      const proj = allProjects.find((p) => p.id === pid);
      if (!proj) return;
      const parts = [
        `Trabalhar no projeto "${proj.nome}" (id: ${proj.id})`,
        proj.repo ? `repo: ${proj.repo}` : '',
        proj.tronco ? `branch base: ${proj.tronco}` : '',
        proj.caminho_local ? `pasta local: ${proj.caminho_local}` : '',
      ].filter(Boolean);
      void app.sendMessage({
        role: 'user',
        content: [{ type: 'text', text: `${parts.join(' · ')}. Quero conferir o status ou enviar uma tarefa para ele.` }],
      });
    });
  });
  document.querySelectorAll('[data-proj-tasks]').forEach((el) => {
    el.addEventListener('click', () => {
      const pid = el.getAttribute('data-proj-tasks') || '';
      uiState.tab = 'tasks';
      uiState.filter = 'all';
      uiState.search = pid;
      render();
    });
  });
  document.querySelectorAll('[data-open-url]').forEach((el) => {
    el.addEventListener('click', () => {
      const url = el.getAttribute('data-open-url');
      if (url) void app.openLink({ url });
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
    scheduleNextRefresh();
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

  restoreTransientDomState(snap);
}

app.ontoolinput = ({ arguments: args }) => {
  const f = typeof args?.filter === 'string' ? args.filter : '';
  if (f === 'projects') {
    uiState.tab = 'projects';
  } else if (f === 'antigravity' || f === 'running' || f === 'error' || f === 'done') {
    uiState.filter = f;
    uiState.tab = 'tasks';
  }
  uiState.loading = true;
  render();
};

app.ontoolresult = (result) => {
  uiState.loading = false;
  if (result.structuredContent) {
    uiState.overview = result.structuredContent as unknown as OverviewData;
    uiState.lastUpdatedAt = fmtNowClock();
  }
  render();
  scheduleNextRefresh();
};

app.onhostcontextchanged = (ctx) => {
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
};

if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      if (refreshTimer !== null) {
        window.clearTimeout(refreshTimer);
        refreshTimer = null;
      }
    } else if (uiState.autoRefresh) {
      void refreshOverview({ silent: true });
    }
  });
}

async function boot(): Promise<void> {
  await app.connect();
  const ctx = app.getHostContext();
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
  if (!uiState.overview) {
    await refreshOverview();
  } else {
    render();
    scheduleNextRefresh();
  }
  if (!uiState.projectsCatalog) {
    void loadProjectsCatalog().then(() => render());
  }
}

void boot();
