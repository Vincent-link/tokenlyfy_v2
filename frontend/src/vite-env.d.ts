/// <reference types="vite/client" />

declare module 'bs58' {
  export function encode(buffer: Uint8Array | number[]): string;
  export function decode(string: string): Uint8Array;
}

interface ImportMetaEnv {
  readonly VITE_API_URL: string;
  readonly VITE_WALLETCONNECT_PROJECT_ID: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
