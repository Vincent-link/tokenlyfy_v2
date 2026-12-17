export type SolanaCluster = 'mainnet-beta' | 'devnet';

const _RPC_SECRET_QUERY_KEYS = new Set([
  'api-key',
  'apikey',
  'api_key',
  'key',
  'token',
  'access_token',
  'secret',
  'auth',
]);

function _viteEnv(): Partial<ImportMetaEnv> {
  return (import.meta.env ?? {}) as Partial<ImportMetaEnv>;
}

export function getSolanaCluster(rawOverride?: string): SolanaCluster {
  const raw = (rawOverride ?? _viteEnv().VITE_SOLANA_CLUSTER)?.trim().toLowerCase();
  if (raw === 'devnet' || raw === 'testnet' || raw === 'test') {
    return 'devnet';
  }
  return 'mainnet-beta';
}

export function isDevnet(): boolean {
  return getSolanaCluster() === 'devnet';
}

export function getDefaultRpcUrl(clusterOverride?: string): string {
  if (getSolanaCluster(clusterOverride) === 'devnet') {
    return 'https://api.devnet.solana.com';
  }
  return 'https://api.mainnet-beta.solana.com';
}

export function hasRpcUrlCredentials(rawUrl: string): boolean {
  const trimmed = rawUrl.trim();
  if (!trimmed) {
    return false;
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.username || parsed.password) {
      return true;
    }
    for (const key of parsed.searchParams.keys()) {
      if (_RPC_SECRET_QUERY_KEYS.has(key.toLowerCase())) {
        return true;
      }
    }
    return false;
  } catch {
    return false;
  }
}

export function resolveFrontendRpcUrl(options?: {
  configuredRpcUrl?: string;
  apiBase?: string;
  origin?: string;
  isDev?: boolean;
  cluster?: string;
}): string {
  const configured = (options?.configuredRpcUrl ?? '').trim();
  if (configured) {
    return configured;
  }
  const rawApiBase =
    options?.apiBase !== undefined ? options.apiBase : options?.isDev ? '/api' : '';
  const apiBase = rawApiBase.trim().replace(/\/+$/, '');
  if (/^https?:\/\//i.test(apiBase)) {
    return `${apiBase}/trading/solana/rpc`;
  }
  const origin = (options?.origin ?? '').trim().replace(/\/+$/, '');
  if (/^https?:\/\//i.test(origin)) {
    return `${origin}${apiBase}/trading/solana/rpc`;
  }
  return getDefaultRpcUrl(options?.cluster);
}

function toWsUrl(httpUrl: string): string {
  return httpUrl.replace(/^https:/i, 'wss:').replace(/^http:/i, 'ws:');
}

export function resolveFrontendWsUrl(options?: {
  configuredRpcUrl?: string;
  configuredWsUrl?: string;
  cluster?: string;
}): string {
  const explicitWs = (options?.configuredWsUrl ?? '').trim();
  if (explicitWs) {
    return explicitWs;
  }
  const configuredRpc = (options?.configuredRpcUrl ?? '').trim();
  if (configuredRpc) {
    return toWsUrl(configuredRpc);
  }
  return toWsUrl(getDefaultRpcUrl(options?.cluster));
}

export function getFrontendRpcUrl(): string {
  const env = _viteEnv();
  return resolveFrontendRpcUrl({
    configuredRpcUrl: env.VITE_SOLANA_RPC_URL,
    apiBase: env.VITE_API_URL,
    origin: typeof window !== 'undefined' ? window.location.origin : '',
    isDev: Boolean(env.DEV),
    cluster: env.VITE_SOLANA_CLUSTER,
  });
}

export function getFrontendWsUrl(): string {
  const env = _viteEnv();
  return resolveFrontendWsUrl({
    configuredRpcUrl: env.VITE_SOLANA_RPC_URL,
    cluster: env.VITE_SOLANA_CLUSTER,
  });
}

export function clusterLabel(): string {
  return isDevnet() ? 'Devnet（测试网）' : 'Mainnet（主网）';
}
