const CACHE_PREFIX = 'stocksaathi_cache_';
const QUEUE_KEY = 'stocksaathi_offline_queue';
const FAILED_KEY = 'stocksaathi_sync_failed';

export function getOfflineQueue() {
  try {
    return JSON.parse(localStorage.getItem(QUEUE_KEY) || '[]');
  } catch {
    return [];
  }
}

function pushOfflineQueue(action) {
  const queue = getOfflineQueue();
  queue.push({
    client_id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
    ...action,
  });
  localStorage.setItem(QUEUE_KEY, JSON.stringify(queue));
  return queue.length;
}

export async function apiGet(path) {
  const cacheKey = CACHE_PREFIX + path;
  try {
    const res = await fetch(path);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    localStorage.setItem(cacheKey, JSON.stringify(data));
    return { data, fromCache: false };
  } catch (err) {
    const cached = localStorage.getItem(cacheKey);
    if (cached) {
      return { data: JSON.parse(cached), fromCache: true };
    }
    throw err;
  }
}

export async function apiPost(path, body, offlineAction = null) {
  try {
    const res = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || `HTTP ${res.status}`);
    }
    return { data, queued: false };
  } catch (err) {
    if (offlineAction && !navigator.onLine) {
      const count = pushOfflineQueue(offlineAction);
      return { data: { queued: true, queueLength: count }, queued: true };
    }
    if (offlineAction && err instanceof TypeError) {
      const count = pushOfflineQueue(offlineAction);
      return { data: { queued: true, queueLength: count }, queued: true };
    }
    throw err;
  }
}

export async function flushOfflineQueue(shopId = 1) {
  const queue = getOfflineQueue();
  if (queue.length === 0) return { synced_count: 0 };
  const res = await fetch('/api/sync', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ shop_id: shopId, actions: queue }),
  });
  if (!res.ok) throw new Error('Sync failed');
  const data = await res.json();
  // Drop only what the server confirmed. Failed actions (e.g. a sale for stock that is no
  // longer there) are moved to a separate list instead of vanishing silently.
  const sentIds = new Set(queue.map((a) => a.client_id));
  const failed = (data.results || []).filter((r) => !r.ok);
  const failedIds = new Set(failed.map((r) => r.client_id));
  const stillQueued = getOfflineQueue().filter((a) => !sentIds.has(a.client_id));
  localStorage.setItem(QUEUE_KEY, JSON.stringify(stillQueued));
  if (failed.length) {
    const prevFailed = JSON.parse(localStorage.getItem(FAILED_KEY) || '[]');
    const failedActions = queue
      .filter((a) => failedIds.has(a.client_id))
      .map((a) => ({ ...a, error: failed.find((f) => f.client_id === a.client_id)?.error }));
    localStorage.setItem(FAILED_KEY, JSON.stringify([...prevFailed, ...failedActions]));
  }
  return { ...data, failed_count: failed.length, failed_errors: failed.map((f) => f.error) };
}
