/// <reference types="vite/client" />

declare module 'qrcode.react' {
  import type { ComponentType, CSSProperties } from 'react';
  interface QRCodeProps {
    value: string;
    size?: number;
    level?: 'L' | 'M' | 'Q' | 'H';
    includeMargin?: boolean;
    bgColor?: string;
    fgColor?: string;
    className?: string;
    style?: CSSProperties;
  }
  const QRCode: ComponentType<QRCodeProps>;
  export default QRCode;
}

interface ImportMetaEnv {
  readonly VITE_API_URL: string;
  readonly VITE_WALLETCONNECT_PROJECT_ID: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
