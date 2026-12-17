/// <reference types="vite/client" />

declare module 'bs58' {
  export function encode(buffer: Uint8Array | number[]): string;
  export function decode(string: string): Uint8Array;
}

interface ImportMetaEnv {
  readonly VITE_API_URL: string;
  readonly VITE_DEFAULT_ROUTE?: string;
  readonly VITE_SOLANA_RPC_URL?: string;
  readonly VITE_SOLANA_CLUSTER?: string;
  readonly VITE_AUTH_IDLE_TIMEOUT_MINUTES?: string;
  readonly VITE_DEV_AUTH_BYPASS_SIGNATURE?: string;
  readonly VITE_ENABLE_EXECUTION_AUDIT?: string;
  readonly VITE_NATIVE_STAKE_ACTIONS_ENABLED?: string;
  readonly VITE_PRIVY_APP_ID?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
