self.addEventListener('push', (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch { data = {}; }
  event.waitUntil(self.registration.showNotification(data.title || 'Noa 价格提醒', {
    body: data.body || '你设置的价格条件已触发。',
    icon: '/favicon.svg',
    badge: '/favicon.svg',
    data: { url: data.url || '/chat' },
    tag: data.alert_id || 'noa-price-alert',
    renotify: false,
  }));
});
self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  let target = `${self.location.origin}/chat`;
  try {
    const rawUrl = typeof event.notification.data?.url === 'string' ? event.notification.data.url : '/chat';
    const parsed = new URL(rawUrl, self.location.origin);
    if (parsed.origin === self.location.origin) {
      target = parsed.href;
    }
  } catch {
    target = `${self.location.origin}/chat`;
  }
  event.waitUntil(clients.matchAll({ type: 'window', includeUncontrolled: true }).then((windows) => {
    const existing = windows.find((client) => client.url.startsWith(self.location.origin));
    if (existing) return existing.focus().then(() => existing.navigate(target));
    return clients.openWindow(target);
  }));
});
