#!/usr/bin/env node
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import readline from 'node:readline';
import { fileURLToPath } from 'node:url';
import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js';
import { z } from 'zod';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PLUGIN_ROOT = path.resolve(__dirname, '..');
const PY_SERVER = path.join(PLUGIN_ROOT, 'dashboard', 'server.py');
const HTML_PATH = process.env.MESH_OBSERVATORY_HTML || path.join(__dirname, 'dist', 'app.html');
const APP_URI = 'ui://observatory/app.html';

class PythonBridgeWorker {
  constructor() {
    this.proc = null;
    this.rl = null;
    this.nextId = 1;
    this.pending = new Map();
  }

  ensureStarted() {
    if (this.proc && !this.proc.killed && this.proc.exitCode === null) {
      return;
    }
    this.proc = spawn('python3', [PY_SERVER, '--stdio-rpc'], {
      stdio: ['pipe', 'pipe', 'pipe'],
      env: process.env,
    });
    this.rl = readline.createInterface({ input: this.proc.stdout });
    this.rl.on('line', (line) => {
      const trimmed = line.trim();
      if (!trimmed) return;
      try {
        const msg = JSON.parse(trimmed);
        const waiter = this.pending.get(msg.id);
        if (!waiter) return;
        this.pending.delete(msg.id);
        clearTimeout(waiter.timer);
        if (msg.ok) waiter.resolve(msg.data);
        else waiter.reject(new Error(msg.error || 'Erro desconhecido no worker Python'));
      } catch {
        // Ignora linhas nao JSON no stdout
      }
    });
    const cleanup = (reason) => {
      for (const [, waiter] of this.pending) {
        clearTimeout(waiter.timer);
        waiter.reject(new Error(reason));
      }
      this.pending.clear();
      this.proc = null;
      this.rl = null;
    };
    this.proc.on('exit', (code) => cleanup(`Worker Python encerrou (exit ${code})`));
    this.proc.on('error', (err) => cleanup(err.message));
  }

  call(action, params = {}, timeoutMs = 25000) {
    this.ensureStarted();
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`Timeout ao executar ${action}`));
      }, timeoutMs);
      this.pending.set(id, { resolve, reject, timer });
      this.proc.stdin.write(JSON.stringify({ id, action, params }) + '\n');
    });
  }
}

const worker = new PythonBridgeWorker();

const server = new McpServer({
  name: 'mesh-observatory',
  version: '1.0.0',
});

server.registerResource(
  'observatory_app',
  APP_URI,
  {
    title: 'Observatório da Malha',
    description: 'Interface interativa da malha Mesh (workers, tasks, cotas e logs ao vivo)',
    mimeType: 'text/html;profile=mcp-app',
    _meta: {
      ui: {
        prefersBorder: false,
      },
    },
  },
  async () => {
    const html = fs.readFileSync(HTML_PATH, 'utf8');
    return {
      contents: [
        {
          uri: APP_URI,
          mimeType: 'text/html;profile=mcp-app',
          text: html,
        },
      ],
    };
  },
);

server.registerTool(
  'open_observatory',
  {
    title: 'Observatório da Malha',
    description: 'Abre o Observatório da Malha Mesh com workers vivos, tarefas, provedores e logs em tempo real.',
    inputSchema: {
      filter: z.enum(['all', 'antigravity', 'running', 'error', 'done', 'projects']).optional(),
    },
    _meta: {
      ui: { resourceUri: APP_URI },
      'com.google.antigravity/ui': {
        entrypoints: [
          { type: 'aux_pane', title: 'Observatório da Malha' },
          { type: 'global', title: 'Observatório da Malha' },
        ],
      },
    },
  },
  async ({ filter }) => {
    const overview = await worker.call('overview', { limit: 100 });
    const k = overview.kpis;
    const summary = `Malha (${overview.transport}): ${k.workers_alive}/${k.workers_total} workers vivos (local ${k.local_alive}, vps ${k.vps_alive}) | rodando: ${k.running_count}, fila: ${k.todo_count}, prontas: ${k.done_count}, erros: ${k.error_count}${filter ? ` | filtro: ${filter}` : ''}.`;
    return {
      content: [{ type: 'text', text: summary }],
      structuredContent: overview,
    };
  },
);

server.registerTool(
  'mesh_overview',
  {
    title: 'Resumo da Malha',
    description: 'Carrega resumo de workers, cotas por provedor e tarefas recentes para o Observatório.',
    inputSchema: {
      limit: z.number().int().min(1).max(300).optional(),
    },
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  async ({ limit }) => {
    const overview = await worker.call('overview', { limit: limit ?? 100 });
    return {
      content: [{ type: 'text', text: JSON.stringify(overview) }],
      structuredContent: overview,
    };
  },
);

server.registerTool(
  'mesh_projects',
  {
    title: 'Catálogo de Projetos da Malha',
    description: 'Lista projetos pessoais e de clientes (Pessoal, IG Educação, Podium Educação) para acesso rápido no Observatório.',
    inputSchema: {},
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  async () => {
    const catalog = await worker.call('projects', {});
    return {
      content: [{ type: 'text', text: JSON.stringify(catalog) }],
      structuredContent: catalog,
    };
  },
);

server.registerTool(
  'mesh_task_detail',
  {
    title: 'Detalhe e Logs da Task',
    description: 'Busca detalhes e stream de logs de uma tarefa para o Observatório.',
    inputSchema: {
      task_id: z.string().min(1),
      limit: z.number().int().min(1).max(500).optional(),
    },
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  async ({ task_id, limit }) => {
    const data = await worker.call('task_detail', { task_id, limit: limit ?? 180 });
    return {
      content: [{ type: 'text', text: JSON.stringify(data) }],
      structuredContent: data,
    };
  },
);

server.registerTool(
  'mesh_recent_logs',
  {
    title: 'Logs Globais da Malha',
    description: 'Busca eventos recentes de todos os workers para o Observatório.',
    inputSchema: {
      limit: z.number().int().min(1).max(300).optional(),
      window: z.string().optional(),
    },
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  async ({ limit, window }) => {
    const data = await worker.call('recent_logs', { limit: limit ?? 120, window: window ?? '1440' });
    return {
      content: [{ type: 'text', text: JSON.stringify(data) }],
      structuredContent: data,
    };
  },
);

server.registerTool(
  'mesh_control_task',
  {
    title: 'Controlar Tarefa',
    description: 'Pausa, retoma ou cancela uma tarefa da malha a partir do Observatório.',
    inputSchema: {
      task_id: z.string().min(1),
      action: z.enum(['pause', 'resume', 'cancel']),
    },
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  async ({ task_id, action }) => {
    const data = await worker.call('control', { task_id, control_action: action });
    return {
      content: [{ type: 'text', text: JSON.stringify(data) }],
      structuredContent: data,
    };
  },
);

const transport = new StdioServerTransport();
await server.connect(transport);
