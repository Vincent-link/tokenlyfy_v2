interface PlaceholderPageProps {
  title: string;
  description?: string;
}

export function PlaceholderPage({ title, description }: PlaceholderPageProps) {
  return (
    <div className="placeholder-page">
      <h1 className="placeholder-page-title">{title}</h1>
      <p className="placeholder-page-desc">{description || '功能建设中，敬请期待。'}</p>
    </div>
  );
}
