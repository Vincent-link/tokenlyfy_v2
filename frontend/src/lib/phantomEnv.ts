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
      '【方案一 · 最快】在你电脑上打开终端，执行：\n' +
      'ssh -L 5173:127.0.0.1:5173 root@38.246.253.74\n' +
      '然后浏览器访问 http://localhost:5173/chat\n\n' +
      '【方案二 · 正式】在域名 DNS 添加 tokenlyfy.zzwanwu.cn → 38.246.253.74，' +
      '在 1Panel 创建该网站并开启 HTTPS，再访问 https://tokenlyfy.zzwanwu.cn/chat'
    );
  }
  if (!getPhantomProvider()) {
    return '未检测到 Phantom 扩展，请安装并解锁钱包后重试。';
  }
  return null;
}
