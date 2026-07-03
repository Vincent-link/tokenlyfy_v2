import QRCode from 'qrcode.react';
import { solanaQrPayload } from '../lib/depositQr';

/** 本地即时渲染充值二维码（不依赖外网 API） */
export function DepositQrCode({
  address,
  size = 200,
  className,
}: {
  address: string;
  size?: number;
  className?: string;
}) {
  const payload = solanaQrPayload(address);
  if (!payload) return null;

  return (
    <QRCode
      value={payload}
      size={size}
      level="M"
      includeMargin
      className={className}
      bgColor="#ffffff"
      fgColor="#000000"
    />
  );
}
