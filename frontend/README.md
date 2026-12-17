# Patyk frontend

Vue 3 + Vite single-page app. See the [root README](../README.md) for what
Patyk is and how to run it.

```sh
npm install
npm run dev            # dev server with hot reload
npm run build          # production build
npm test               # unit tests (vitest)
npm run coverage       # unit tests with the coverage gate
```

## Visual test

`npm run test:visual` builds the app and checks layout, contrast and
accessibility in headless chromium, in the dark and the light theme.
Screenshots go to `tests/visual/out` (git-ignored). It needs two tools that
are not in `package.json`:

- `playwright-core` and a chromium: set `PLAYWRIGHT_CORE` (the module
  directory) and, if needed, `PLAYWRIGHT_BROWSERS_PATH`; otherwise
  `~/.npm/_npx/*/node_modules/playwright-core` is searched.
- `axe-core`: set `AXE_CORE` (its module directory), or fetch it once with
  `npx --yes -p axe-core@4 node -e 0`.

The test exits non-zero when a tool is missing.
