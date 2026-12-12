<script setup>
import { RouterView } from 'vue-router'
</script>

<template>
  <RouterView />
</template>

<style>
:root {
  color-scheme: dark;

  --bg: #0b1120;
  --side: #0d1525;
  --surface: #111827;
  --surface-h: #1a2332;
  --surface2: #182234;
  --raised: #1e293b;

  --border: #1e293b;
  --border-soft: rgba(30, 41, 59, .5);
  --border-strong: #334155;
  --border-input: #475569;

  --text: #e2e8f0;
  --text2: #94a3b8;
  --text3: #7b8aa3;
  --text-on-accent: #ffffff;

  --accent: #3b82f6;
  --accent-fill: #2563eb;
  --accent-fill-h: #3b82f6;
  --accent2: #60a5fa;
  --accent-soft: rgba(59, 130, 246, .10);
  --accent-soft2: rgba(59, 130, 246, .16);
  --accent-ring: 0 0 0 2px rgba(59, 130, 246, .25);
  --on-accent: #ffffff;

  --green: #34d399;  --green-fill: #10b981;  --green-soft: rgba(16, 185, 129, .12);
  --orange: #fbbf24; --orange-fill: #f59e0b; --orange-soft: rgba(245, 158, 11, .12);
  --red: #f87171;    --red-fill: #dc2626;    --red-soft: rgba(239, 68, 68, .12);
  --pink: #a78bfa;   --pink-soft: rgba(139, 92, 246, .12);
  --slate-soft: rgba(100, 116, 139, .14);

  --type: 'Archivo', 'Noto Sans TC', 'Microsoft JhengHei', 'PingFang TC',
          system-ui, sans-serif;
  --mono: 'Cascadia Mono', 'JetBrains Mono', ui-monospace, Consolas,
          'Noto Sans TC', 'Microsoft JhengHei', monospace;

  --fs-xs: 12px;
  --fs-sm: 13px;
  --fs-md: 14px;
  --fs-lg: 16px;
  --fs-xl: 22px;
  --fs-stat: 28px;
  --lh: 1.55;

  --s-1: 4px;  --s-2: 8px;  --s-3: 12px;  --s-4: 16px;
  --s-5: 20px; --s-6: 24px; --s-8: 32px;  --s-10: 40px; --s-12: 48px;

  --r-sm: 4px;
  --r-md: 6px;
  --r-lg: 8px;
  --r-full: 999px;

  --shadow-pop: 0 10px 30px rgba(0, 0, 0, .45), 0 0 0 1px var(--border);

  --t-fast: 100ms ease;
  --t-base: 150ms ease;
  --t-slow: 250ms cubic-bezier(.2, .8, .2, 1);

  --side-w: 240px;
  --bar-h: 56px;
}

::selection { background: rgba(59, 130, 246, .3); }
::-webkit-scrollbar-thumb { background: rgba(148, 163, 184, .14); border-radius: 3px; }
::-webkit-scrollbar-thumb:hover { background: rgba(148, 163, 184, .28); }

* { margin: 0; padding: 0; box-sizing: border-box; }

body {
  font-family: var(--type);
  font-size: 14px;
  line-height: 1.5;
  background: var(--bg);
  color: var(--text);
  min-height: 100vh;
  -webkit-font-smoothing: antialiased;
}

.num, .row, .pager, .facets, .chip { font-variant-numeric: tabular-nums; }

button { font: inherit; color: inherit; cursor: pointer; background: none; border: none; }
input, select {
  font: inherit;
  background: var(--surface2);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 0.45rem 0.6rem;
  outline: none;
}
input:focus, select:focus { border-color: var(--accent); }

.btn {
  border: 1px solid var(--border); border-radius: 7px; background: var(--surface2);
  padding: 0.42rem 0.95rem; font-size: 0.85rem; font-weight: 500; flex: none;
}
.btn:hover:enabled { border-color: var(--accent); color: var(--accent2); }
.btn.primary {
  background: var(--accent-fill); border-color: var(--accent-fill);
  color: var(--on-accent); font-weight: 600;
}
.btn.primary:hover:enabled {
  background: var(--accent-fill-h); border-color: var(--accent-fill-h); color: var(--on-accent);
}
.btn:disabled { opacity: 0.35; cursor: default; }
.card { cursor: pointer; display: flex; flex-direction: column; }
.badge {
  font-size: 0.66rem; padding: 0.1rem 0.4rem; border-radius: 4px;
  background: var(--surface2); color: var(--text2);
}
.empty { padding: 4rem 1rem; text-align: center; color: var(--text2); }
.empty p { margin-bottom: 1rem; }
</style>
