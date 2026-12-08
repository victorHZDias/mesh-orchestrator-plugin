import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import esbuild from 'esbuild';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const entry = path.join(__dirname, 'src', 'app.ts');
const distDir = path.join(__dirname, 'dist');
const outHtml = path.join(distDir, 'app.html');

fs.mkdirSync(distDir, { recursive: true });

const result = await esbuild.build({
  entryPoints: [entry],
  bundle: true,
  write: false,
  format: 'iife',
  platform: 'browser',
  target: ['es2022'],
  minify: true,
});

const bundledJs = result.outputFiles[0].text;

const html = `<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Observatório da Malha</title>
  <style>
    :root {
      color-scheme: dark light;
      --bg: var(--color-background-primary, #0b0f17);
      --bg-sec: var(--color-background-secondary, #121824);
      --bg-ter: var(--color-background-tertiary, #182132);
      --fg: var(--color-text-primary, #edf2f7);
      --fg-sec: var(--color-text-secondary, #94a3b8);
      --border: var(--color-border-primary, rgba(148, 163, 184, 0.2));
      --ok: var(--color-text-success, #34d399);
      --warn: var(--color-text-warning, #fbbf24);
      --err: var(--color-text-danger, #fb7185);
      --info: var(--color-text-info, #38bdf8);
      --accent: #38bdf8;
      --font: var(--font-sans, system-ui, -apple-system, Segoe UI, sans-serif);
      --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, monospace;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      background: var(--bg);
      color: var(--fg);
      font-family: var(--font);
      font-size: 13px;
      line-height: 1.4;
      padding: 12px;
    }
    .mono { font-family: var(--mono); }
    .row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .between { justify-content: space-between; }
    .header {
      padding-bottom: 10px;
      border-bottom: 1px solid var(--border);
      margin-bottom: 12px;
    }
    .title { font-size: 15px; font-weight: 700; display: flex; align-items: center; gap: 8px; }
    .sub { font-size: 11px; color: var(--fg-sec); font-family: var(--mono); }
    button {
      background: var(--bg-ter);
      color: var(--fg);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 5px 10px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
    }
    button:hover { border-color: var(--accent); }
    button.primary { border-color: var(--accent); color: var(--accent); }
    button.danger { border-color: var(--err); color: var(--err); }
    input[type="search"] {
      background: var(--bg-sec);
      color: var(--fg);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 5px 9px;
      font-size: 12px;
      min-width: 170px;
    }
    .kpis {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
      gap: 8px;
      margin-bottom: 12px;
    }
    .kpi {
      background: var(--bg-sec);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 9px 10px;
    }
    .kpi-l { font-size: 10px; text-transform: uppercase; letter-spacing: 0.06em; color: var(--fg-sec); }
    .kpi-v { font-size: 20px; font-weight: 700; font-family: var(--mono); margin-top: 2px; }
    .kpi-s { font-size: 11px; color: var(--fg-sec); font-family: var(--mono); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .live-dot {
      display: inline-block;
      width: 7px;
      height: 7px;
      border-radius: 50%;
      background: var(--ok);
      margin-right: 6px;
      animation: live-pulse 1.8s ease-in-out infinite;
    }
    @keyframes live-pulse {
      0%, 100% { opacity: 1; transform: scale(1); }
      50% { opacity: 0.4; transform: scale(0.85); }
    }
    .card {
      background: var(--bg-sec);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 10px;
      margin-bottom: 10px;
    }
    .pill {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      padding: 3px 9px;
      border-radius: 999px;
      font-size: 11px;
      border: 1px solid var(--border);
      background: var(--bg-ter);
      color: var(--fg-sec);
      cursor: pointer;
    }
    .pill.active { border-color: var(--accent); color: var(--accent); }
    .prov-bar {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 3px 8px;
      border-radius: 6px;
      border: 1px solid var(--border);
      background: var(--bg-ter);
      font-size: 11px;
      font-family: var(--mono);
    }
    .task-item {
      border: 1px solid var(--border);
      background: var(--bg-sec);
      border-radius: 8px;
      padding: 9px 11px;
      margin-bottom: 8px;
      cursor: pointer;
    }
    .task-item:hover { border-color: var(--accent); }
    .proj-card {
      border: 1px solid var(--border);
      background: var(--bg-sec);
      border-radius: 8px;
      padding: 10px 11px;
      margin-bottom: 8px;
    }
    .proj-card:hover { border-color: var(--accent); }
    .st {
      font-size: 10px;
      font-weight: 700;
      text-transform: uppercase;
      font-family: var(--mono);
      padding: 2px 6px;
      border-radius: 4px;
      border: 1px solid var(--border);
    }
    .st-done { color: var(--ok); border-color: var(--ok); }
    .st-run { color: var(--warn); border-color: var(--warn); }
    .st-err { color: var(--err); border-color: var(--err); }
    .st-info { color: var(--info); border-color: var(--info); }
    .detail-box {
      border: 1px solid var(--accent);
      background: var(--bg-sec);
      border-radius: 8px;
      padding: 10px;
      margin-bottom: 12px;
    }
    pre {
      background: var(--bg);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 8px;
      font-family: var(--mono);
      font-size: 11px;
      white-space: pre-wrap;
      word-break: break-word;
      max-height: 260px;
      overflow-y: auto;
      margin-top: 6px;
    }
    .hidden { display: none !important; }
    .empty { padding: 24px; text-align: center; color: var(--fg-sec); }
  </style>
</head>
<body>
  <div id="app"><div class="empty">Conectando ao Observatório da Malha...</div></div>
  <script>${bundledJs}</script>
</body>
</html>`;

fs.writeFileSync(outHtml, html, 'utf8');
console.log(`Built ${outHtml} (${Buffer.byteLength(html)} bytes)`);
