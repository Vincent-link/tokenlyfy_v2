import bs58 from 'bs58';
import { expect, test, type Page } from '@playwright/test';

const MOCK_SOL_ADDRESS = 'So11111111111111111111111111111111111111112';
const TEST_PUBKEY_BYTES = Array.from(bs58.decode(MOCK_SOL_ADDRESS));
const MOCK_USER_ID = `addr_sol_${MOCK_SOL_ADDRESS}`;
const USDC_MINT = 'EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v';

async function installMockWalletStandard(page: Page, address: string) {
  await page.addInitScript(
    ({ addr, pubkeyBytes }) => {
      const account = {
        address: addr,
        publicKey: new Uint8Array(pubkeyBytes),
        chains: ['solana:mainnet', 'solana:devnet'],
        features: [
          'standard:connect',
          'standard:disconnect',
          'solana:signMessage',
          'solana:signTransaction',
          'solana:signAndSendTransaction',
        ],
      };
      const listeners = new Set<(event: unknown) => void>();
      const wallet = {
        version: '1.0.0',
        name: 'MockPhantom',
        icon: 'data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHdpZHRoPSIyNCIgaGVpZ2h0PSIyNCI+PGNpcmNsZSBjeD0iMTIiIGN5PSIxMiIgcj0iMTAiIGZpbGw9IiM3YzNhZWQiLz48L3N2Zz4=',
        chains: ['solana:mainnet', 'solana:devnet'],
        accounts: [account],
        features: {
          'standard:connect': {
            version: '1.0.0',
            connect: async () => {
              listeners.forEach((cb) => cb({ accounts: [account] }));
              return { accounts: [account] };
            },
          },
          'standard:disconnect': {
            version: '1.0.0',
            disconnect: async () => {
              listeners.forEach((cb) => cb({ accounts: [] }));
            },
          },
          'standard:events': {
            version: '1.0.0',
            on: (_event: string, listener: (e: unknown) => void) => {
              listeners.add(listener);
              return () => listeners.delete(listener);
            },
          },
          'solana:signMessage': {
            version: '1.0.0',
            signMessage: async ({ message }: { message: Uint8Array }) => [
              {
                signedMessage: message,
                signature: new Uint8Array(64).fill(7),
              },
            ],
          },
          'solana:signTransaction': {
            version: '1.0.0',
            supportedTransactionVersions: ['legacy', 0],
            signTransaction: async (...inputs: Array<{ transaction: Uint8Array }>) =>
              inputs.map(({ transaction }) => ({ signedTransaction: transaction })),
          },
          'solana:signAndSendTransaction': {
            version: '1.0.0',
            supportedTransactionVersions: ['legacy', 0],
            signAndSendTransaction: async () => [{ signature: new Uint8Array(64).fill(9) }],
          },
        },
      };

      const register = (api: { register: (w: unknown) => void }) => {
        api.register(wallet);
      };
      window.addEventListener('wallet-standard:app-ready', (event: Event) => {
        const detail = (event as CustomEvent<{ register: (w: unknown) => void }>).detail;
        if (detail && typeof detail.register === 'function') {
          register(detail);
        }
      });
      window.dispatchEvent(
        new CustomEvent('wallet-standard:register-wallet', {
          detail: Object.freeze({ register }),
        }),
      );
    },
    { addr: address, pubkeyBytes: TEST_PUBKEY_BYTES },
  );
}

test('E2E Flow 1: protected route redirect and SIWS wallet standard login', async ({ page }) => {
  let loggedIn = false;
  let linkCalled = false;

  await installMockWalletStandard(page, MOCK_SOL_ADDRESS);
  await page.route('http://127.0.0.1:4173/**', async (route) => {
    const rt = route.request().resourceType();
    if (rt !== 'fetch' && rt !== 'xhr') return route.continue();
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^\/api/, '');

    if (path === '/wallet/auth/session') {
      if (!loggedIn) {
        return route.fulfill({ status: 401, contentType: 'application/json', body: JSON.stringify({ ok: false, error: 'Unauthorized' }) });
      }
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ok: true,
          user_id: MOCK_USER_ID,
          expires_at: new Date(Date.now() + 86_400_000).toISOString(),
        }),
      });
    }
    if (path === '/wallet/auth/nonce') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ok: true,
          challenge_id: 'chal-e2e-1',
          message: `Sign in to Noa\nAddress: ${MOCK_SOL_ADDRESS}\nNonce: e2e-1`,
        }),
      });
    }
    if (path === '/wallet/link') {
      linkCalled = true;
      loggedIn = true;
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ ok: true, user_id: MOCK_USER_ID }),
      });
    }
    if (path === '/wallet/portfolio') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ok: true,
          user_id: MOCK_USER_ID,
          summary: 'SOL 1.50',
          by_chain: { [`solana:${MOCK_SOL_ADDRESS}`]: 'SOL 1.50' },
          by_chain_tokens: {
            [`solana:${MOCK_SOL_ADDRESS}`]: [
              { kind: 'native', symbol: 'SOL', name: 'Solana', amount_human: '1.5', usd_estimate: '240.00', mint: MOCK_SOL_ADDRESS },
            ],
          },
          by_chain_positions: {},
          errors: [],
          from_cache: false,
          sync_status: 'fresh',
        }),
      });
    }
    if (path === '/wallet/activities') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ ok: true, activities: [], analytics: null, sync_status: 'fresh' }),
      });
    }
    if (path === '/chat/sessions') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true, sessions: [] }) });
    }
    if (path === '/alerts/notifications') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true, notifications: [] }) });
    }
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true }) });
  });

  await page.goto('/portfolio');
  await expect(page).toHaveURL(/\/login\?from=%2Fportfolio/);

  const connectBtn = page.getByRole('button', { name: /(?:连接|Connect) MockPhantom/i });
  await expect(connectBtn).toBeVisible();
  await connectBtn.click();

  await expect(page).toHaveURL(/\/portfolio$/);
  expect(linkCalled).toBe(true);
  await expect(page.getByTestId('wallet-pill')).toBeVisible();
  await expect(page.getByTestId('wallet-pill')).toContainText('So11…1112');
});

test('E2E Flow 2: NDJSON chat streaming, thinking trace, and swap review boundary', async ({ page }) => {
  await page.route('http://127.0.0.1:4173/**', async (route) => {
    const rt = route.request().resourceType();
    if (rt !== 'fetch' && rt !== 'xhr') return route.continue();
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^\/api/, '');

    if (path === '/wallet/auth/session') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ok: true,
          user_id: MOCK_USER_ID,
          expires_at: new Date(Date.now() + 86_400_000).toISOString(),
        }),
      });
    }
    if (path === '/chat/sessions') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true, sessions: [] }) });
    }
    if (path === '/alerts/notifications') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true, notifications: [] }) });
    }
    if (path === '/trading/prompts/recommended') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true, prompts: [] }) });
    }
    if (path === '/solana/swap/capabilities') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ ok: true, can_quote: true, can_prepare: true, can_submit: false }),
      });
    }
    if (path === '/solana/swap/preview') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ok: true,
          input_mint: MOCK_SOL_ADDRESS,
          output_mint: USDC_MINT,
          in_amount: '100000000',
          out_amount: '16000000',
          input_decimals: 9,
          output_decimals: 6,
          slippage_bps: 50,
          price_impact_pct: '0.02',
          route_labels: ['Whirlpool'],
          quote_summary: '0.1 SOL → 16.00 USDC',
        }),
      });
    }
    if (path === '/trading/chat/stream') {
      const body = route.request().postDataJSON() as { message: string };
      const isSwap = body.message.includes('兑换');
      const reply = isSwap
        ? '已为你生成 0.1 SOL 兑换 USDC 的预览草稿，尚未向钱包发送签名请求。'
        : '第一段：这是通过真流式管线返回的链上核验说明。\n第二段：所有交易均由你本人签名确认。';
      const ndjson = [
        JSON.stringify({ type: 'status', message: 'Flash 语义解析 · 识别意图与操作参数' }),
        JSON.stringify({ type: 'status', message: '回答生成 · 正在组织查询结果' }),
        JSON.stringify({ type: 'answer_delta', delta: reply.slice(0, 18) }),
        JSON.stringify({ type: 'answer_delta', delta: reply.slice(18) }),
        JSON.stringify({
          type: 'done',
          response: {
            ok: true,
            reply,
            user_id: MOCK_USER_ID,
            session_id: 'e2e-session-1',
            stream_mode: 'provider_native',
            delivery_mode: 'live_stream',
            analysis_steps: [
              'Flash 语义解析 · 识别意图与操作参数',
              '回答生成 · 正在组织查询结果',
            ],
            quick_actions: [
              { id: 'portfolio', label: '查看我的持仓', kind: 'navigate', target: 'portfolio' },
            ],
            swap_intent: isSwap
              ? {
                  amount: '0.1',
                  input_symbol: 'SOL',
                  input_mint: MOCK_SOL_ADDRESS,
                  output_symbol: 'USDC',
                  output_mint: USDC_MINT,
                  auto_preview: true,
                }
              : null,
            assistant_message_id: isSwap ? 2 : 1,
          },
        }),
      ].join('\n') + '\n';
      return route.fulfill({
        status: 200,
        contentType: 'application/x-ndjson',
        body: ndjson,
      });
    }
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true }) });
  });

  await page.goto('/chat');
  const input = page.locator('.chat-input-main');
  await expect(input).toBeEnabled();

  await input.fill('介绍一下你的安全边界');
  await input.press('Enter');

  await expect(page.getByText('第一段：这是通过真流式管线返回的链上核验说明。')).toBeVisible();
  await expect(page.getByText('第二段：所有交易均由你本人签名确认。')).toBeVisible();

  // Thinking trace starts collapsed and expands on click
  const traceDetails = page.locator('details.chat-execution-trace').first();
  await expect(traceDetails).toBeVisible();
  await expect(traceDetails).not.toHaveAttribute('open', '');
  await traceDetails.locator('summary').click();
  await expect(traceDetails).toHaveAttribute('open', '');
  await expect(traceDetails).toContainText('Flash 语义解析');

  // Second prompt with swap intent renders swap preview without auto-signing
  await input.fill('把 0.1 SOL 兑换成 USDC');
  await input.press('Enter');
  await expect(page.getByText('尚未向钱包发送签名请求')).toBeVisible();
});

test('E2E Flow 3: React Query caching across Discover tabs, Alerts mutation sync, and logout', async ({ page }) => {
  const discoverCalls: Record<string, number> = {};
  let notifications = [
    {
      id: 'notif-1',
      title: 'SOL 价格到达目标',
      body: 'SOL 已高于 $160.00',
      created_at: new Date().toISOString(),
      read_at: null as string | null,
      payload: { url: '/alerts' },
    },
  ];
  let logoutCalled = false;

  await page.route('http://127.0.0.1:4173/**', async (route) => {
    const rt = route.request().resourceType();
    if (rt !== 'fetch' && rt !== 'xhr') return route.continue();
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^\/api/, '');

    if (path === '/wallet/auth/session') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ok: true,
          user_id: MOCK_USER_ID,
          expires_at: new Date(Date.now() + 86_400_000).toISOString(),
        }),
      });
    }
    if (path === '/wallet/auth/logout') {
      logoutCalled = true;
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true }) });
    }
    if (path === '/chat/sessions') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true, sessions: [] }) });
    }
    if (path === '/alerts/notifications' && route.request().method() === 'GET') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ ok: true, notifications }),
      });
    }
    if (path === '/alerts/notifications/read-all') {
      notifications = notifications.map((n) => ({ ...n, read_at: new Date().toISOString() }));
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true }) });
    }
    if (path === '/alerts') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ok: true,
          alerts: [
            {
              id: 'alert-1',
              symbol: 'SOL',
              mint: MOCK_SOL_ADDRESS,
              direction: 'above',
              threshold_usd: 160,
              status: 'active',
              created_at: new Date().toISOString(),
            },
          ],
        }),
      });
    }
    if (path === '/trading/solana/discover') {
      const cat = url.searchParams.get('category') || 'toporganicscore';
      discoverCalls[cat] = (discoverCalls[cat] || 0) + 1;
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ok: true,
          candidates: [
            {
              token: {
                symbol: cat === 'toptraded' ? 'JUP' : 'BONK',
                name: cat === 'toptraded' ? 'Jupiter' : 'Bonk',
                mint: cat === 'toptraded' ? 'JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN' : 'DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263',
                price_usd: 0.85,
                liquidity_usd: 5_000_000,
              },
              risk: { score: 85, level: 'low', warnings: [], flags: [] },
              rationale: ['高流动性候选资产'],
            },
          ],
        }),
      });
    }
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true }) });
  });

  // 1. Discover page: verify React Query caches tabs without refetching
  await page.goto('/discover');
  await expect(page.getByText('BONK', { exact: true })).toBeVisible();
  expect(discoverCalls.toporganicscore).toBe(1);

  await page.getByRole('button', { name: '交易活跃' }).click();
  await expect(page.getByText('JUP', { exact: true })).toBeVisible();
  expect(discoverCalls.toptraded).toBe(1);

  await page.getByRole('button', { name: '自然活跃' }).click();
  await expect(page.getByText('BONK', { exact: true })).toBeVisible();
  expect(discoverCalls.toporganicscore).toBe(1); // served from React Query cache!

  // 2. Alerts page: verify shared React Query cache updates header badge on mark-all-read
  await page.goto('/alerts');
  await expect(page.getByText('SOL 价格到达目标')).toBeVisible();
  await expect(page.getByRole('button', { name: /价格提醒，1 条未读/ })).toBeVisible();
  await page.getByRole('button', { name: '全部已读' }).click();
  await expect(page.getByRole('button', { name: '价格提醒' })).toBeVisible();

  // 3. Logout clears session and displays Login button
  await page.getByRole('button', { name: '退出' }).click();
  expect(logoutCalled).toBe(true);
  await expect(page.getByRole('button', { name: /^(?:登录|Login)$/ })).toBeVisible();
});
