import { useMemo } from 'react';
import { useI18n } from '../i18n/I18nContext';
import { encodeQrMatrix } from '../lib/qrMatrix';
import { solanaQrPayload } from '../lib/depositQr';

interface DepositQrCodeProps {
  address: string;
  size?: number;
  className?: string;
}

const QUIET_ZONE = 4;

/** Local SVG QR renderer — never sends wallet addresses to external image hosts. */
export function DepositQrCode({ address, size = 200, className }: DepositQrCodeProps) {
  const { pick } = useI18n();
  const qr = useMemo(() => {
    const payload = solanaQrPayload(address);
    if (!payload) return null;
    try {
      return encodeQrMatrix(payload);
    } catch {
      return null;
    }
  }, [address]);

  if (!qr) return null;
  const viewSize = qr.size + QUIET_ZONE * 2;
  const pathParts: string[] = [];
  for (let r = 0; r < qr.size; r += 1) {
    for (let c = 0; c < qr.size; c += 1) {
      if (qr.modules[r][c]) {
        pathParts.push(`M${c + QUIET_ZONE},${r + QUIET_ZONE}h1v1h-1z`);
      }
    }
  }

  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      width={size}
      height={size}
      viewBox={`0 0 ${viewSize} ${viewSize}`}
      shapeRendering="crispEdges"
      role="img"
      aria-label={pick('收款地址二维码', 'Deposit address QR code')}
      className={className}
    >
      <rect width={viewSize} height={viewSize} fill="#ffffff" />
      <path d={pathParts.join('')} fill="#0b0d12" />
    </svg>
  );
}
