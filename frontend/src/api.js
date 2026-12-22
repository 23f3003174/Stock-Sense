const CACHE_PREFIX = 'stocksense_cache_';
const QUEUE_KEY = 'stocksense_offline_queue';
const FAILED_KEY = 'stocksense_sync_failed';
const TOKEN_KEY = 'stocksense_token';

export function getToken() {
  return localStorage.getItem(TOKEN_KEY) || '';
}

export function setToken(token) {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

/** Log out on this device: forget the token and cached shop data (not the offline queue). */
export function clearSession() {
  setToken('');
  Object.keys(localStorage)
    .filter((k) => k.startsWith(CACHE_PREFIX))
    .forEach((k) => localStorage.removeItem(k));
}

function authHeaders(extra = {}) {
  const token = getToken();
  return token ? { ...extra, Authorization: `Bearer ${token}` } : extra;
}

// A 401 means the login expired or was removed: tell the app to show the login screen.
function checkAuth(res) {
  if (res.status === 401 && getToken()) {
    window.dispatchEvent(new Event('stocksense:logout'));
  }
}

/** Errors the server answered with (bad input, not allowed) must not be hidden by the cache. */
class HttpError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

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
    const res = await fetch(path, { headers: authHeaders() });
    checkAuth(res);
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new HttpError(body.detail || `HTTP ${res.status}`, res.status);
    }
    const data = await res.json();
    localStorage.setItem(cacheKey, JSON.stringify(data));
    return { data, fromCache: false };
  } catch (err) {
    const cached = err instanceof HttpError ? null : localStorage.getItem(cacheKey);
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
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(body),
    });
    checkAuth(res);
    const data = await res.json();
    if (!res.ok) {
      const detail = Array.isArray(data.detail)
        ? data.detail.map((d) => `${(d.loc || []).slice(-1)[0]}: ${d.msg}`).join('; ')
        : data.detail;
      throw new HttpError(detail || `HTTP ${res.status}`, res.status);
    }
    return { data, queued: false };
  } catch (err) {
    if (offlineAction && !navigator.onLine) {
      const count = pushOfflineQueue(offlineAction);
      return { data: { queued: true, queueLength: count }, queued: true };
    }
    if (err instanceof HttpError) throw err;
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
    headers: authHeaders({ 'Content-Type': 'application/json' }),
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

export async function apiDelete(path) {
  const res = await fetch(path, { method: 'DELETE', headers: authHeaders() });
  checkAuth(res);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

/** Today's date on this phone, YYYY-MM-DD. */
export function todayLocal() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

export async function apiPatch(path, body) {
  const res = await fetch(path, {
    method: 'PATCH',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(body),
  });
  checkAuth(res);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `HTTP ${res.status}`);
  return data;
}
