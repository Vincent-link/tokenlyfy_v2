export interface PhantomProvider {
  isPhantom?: boolean;
  connect: (opts?: { onlyIfTrusted?: boolean }) => Promise<{ publicKey: { toBase58: () => string } }>;
  disconnect: () => Promise<void>;
  signMessage?: (
    message: Uint8Array,
    display?: 'utf8' | 'hex',
  ) => Promise<Uint8Array | { signature: Uint8Array; publicKey?: { toBase58: () => string } }>;
  signTransaction?: (transaction: unknown) => Promise<unknown>;
  publicKey?: { toBase58: () => string } | null;
}

export function getPhantomProvider(): PhantomProvider | null {
  if (typeof window === 'undefined') return null;
  const w = window as Window & {
    phantom?: { solana?: PhantomProvider };
  };
  // Never fall back to window.solana: Backpack and other wallets may inject it.
  const p = w.phantom?.solana ?? null;
  if (!p) return null;
  if (p.isPhantom !== true) return null;
  return p;
}

/** 当前页面环境是否允许 Phantom 扩展注入并授权 */
export function getPhantomConnectBlockReason(): string | null {
  if (typeof window === 'undefined') return null;
  const { hostname, protocol } = window.location;
  const isLocal = hostname === 'localhost' || hostname === '127.0.0.1';
  const isHttps = protocol === 'https:';
  if (!isLocal && !isHttps) {
    return (
      'Phantom 无法在当前地址连接（仅支持 HTTPS 或 localhost）。\n\n' +
      '请通过项目配置的 HTTPS 域名访问；本地开发请使用 http://localhost。' +
      '如果页面由远程服务器提供，请联系管理员为该域名启用有效 TLS 证书。'
    );
  }
  if (!getPhantomProvider()) {
    return '未检测到 Phantom 扩展，请安装并解锁钱包后重试。';
  }
  return null;
}
