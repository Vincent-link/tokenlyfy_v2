import { existsSync, readdirSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { defineConfig } from '@playwright/test';

function resolveLocalHeadlessShell(): string | undefined {
  const cacheDir = join(homedir(), 'Library', 'Caches', 'ms-playwright');
  if (!existsSync(cacheDir)) return undefined;
  const dirs = readdirSync(cacheDir)
    .filter((name) => name.startsWith('chromium_headless_shell-'))
    .sort()
    .reverse();
  for (const dir of dirs) {
    for (const arch of ['chrome-headless-shell-mac-arm64', 'chrome-headless-shell-mac-x64']) {
      const candidate = join(cacheDir, dir, arch, 'chrome-headless-shell');
      if (existsSync(candidate)) return candidate;
    }
  }
  return undefined;
}

const HEADLESS_SHELL = resolveLocalHeadlessShell();
const SYSTEM_CHROME_PATH = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const useSystemChrome =
  !HEADLESS_SHELL
  && existsSync(SYSTEM_CHROME_PATH)
  && !process.env.PLAYWRIGHT_USE_BUNDLED_CHROMIUM;

export default defineConfig({
  testDir: './e2e',
  timeout: 45_000,
  expect: {
    timeout: 10_000,
  },
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  reporter: [['list']],
  use: {
    baseURL: 'http://127.0.0.1:4173',
    headless: true,
    channel: useSystemChrome ? 'chrome' : undefined,
    trace: 'off',
    launchOptions: {
      ...(HEADLESS_SHELL ? { executablePath: HEADLESS_SHELL } : {}),
      args: ['--use-mock-keychain', '--no-proxy-server'],
    },
  },
  webServer: {
    command: 'env -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy npx vite preview --host 127.0.0.1 --port 4173 --strictPort',
    url: 'http://127.0.0.1:4173',
    reuseExistingServer: !process.env.CI,
    timeout: 30_000,
  },
});
