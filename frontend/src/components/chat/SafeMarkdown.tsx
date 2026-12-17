import type { AnchorHTMLAttributes, ReactNode } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { isSafeExternalUrl } from '../../lib/safeExternalUrl';

function SafeExternalLink({
  href,
  children,
}: AnchorHTMLAttributes<HTMLAnchorElement> & { children?: ReactNode }) {
  const safeHref = isSafeExternalUrl(href);
  if (!safeHref) {
    return <span className="safe-link-blocked">{children}</span>;
  }
  return (
    <a href={safeHref} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}

export function SafeMarkdown({ children }: { children: string }) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      disallowedElements={['img']}
      unwrapDisallowed
      components={{ a: SafeExternalLink }}
    >
      {children}
    </ReactMarkdown>
  );
}
