# Liang legacy Vue frontend archive

Status: **frozen / read-only / excluded from the active build**

This directory contains the complete tracked source of the former Vue 3 main
frontend as it existed at the archive baseline. It is retained for historical
reference only. The active product is rebuilt from scratch in `/frontend` with
React and TypeScript.

## Archive metadata

- Archived: 2026-07-12 (Asia/Hong_Kong)
- Source commit: `f15bf391ccee3a0e65ccbdcb9eed2d3a40bc9cae`
- Source commit subject: `docs(l1): document realtime capability roadmap`
- Original project path: `/frontend`
- Archived project path: `/archive/frontend-vue-legacy-20260712/frontend`
- Tracked files: 57
- Last verification: `npm run build` passed before archival
- Legacy build output: 531.48 kB JavaScript / 162.59 kB gzip

## What is intentionally excluded

- `node_modules/`
- `dist/`
- logs, caches, temporary files, and local environment files
- the temporary shadcn-vue scaffolding created after the archive baseline

## Maintenance policy

- Do not import code, assets, fonts, or styles from this archive.
- Do not include this directory in the active Vite, TypeScript, ESLint, or test
  configuration.
- Do not add product fixes here. Reproduce any still-relevant behavior cleanly
  in the active React application through documented API contracts.
- The legacy manual spot/futures trading terminal, order-entry controls, account
  panels, and exchange-style visual language are not migration sources for the
  new quantitative research product.

The separate process-manager UI at `/cmd/workbench-manager/frontend` is not part
of this archive and remains an independent Vue application.
