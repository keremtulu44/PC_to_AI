// Worker birim testleri — çalıştırma:  node cloudflare/worker/test/worker.test.mjs
// Global fetch sahte bir Response döndürecek şekilde değiştirilir; ağ gerekmez.
import worker from '../src/worker.js';

const TOKEN = 'birim-test-token-0123456789abcdef0123456789abcdef';
const UPSTREAM = 'https://pc-agent.example.com';

let calls = [];
let nextUpstream = null;

globalThis.fetch = async (url, init) => {
  calls.push({ url: String(url), init });
  if (nextUpstream instanceof Error) throw nextUpstream;
  if (typeof nextUpstream === 'function') return nextUpstream(url, init);
  return new Response(JSON.stringify({ ok: true, from: 'upstream' }), {
    status: 200,
    headers: { 'content-type': 'application/json', 'x-upstream': 'yes' },
  });
};

function makeRequest(path, { method = 'POST', token = TOKEN, body = '{"jsonrpc":"2.0","id":1,"method":"ping"}', headers = {} } = {}) {
  const h = new Headers({ 'content-type': 'application/json', ...headers });
  if (token) h.set('authorization', `Bearer ${token}`);
  return new Request(`https://bridge.example.com${path}`, { method, headers: h, body: method === 'GET' || method === 'HEAD' ? undefined : body });
}

const env = { UPSTREAM, BRIDGE_TOKEN: TOKEN };
let passed = 0;
let failed = 0;

async function check(name, fn) {
  calls = [];
  nextUpstream = null;
  try {
    await fn();
    passed++;
    console.log(`  ok   ${name}`);
  } catch (err) {
    failed++;
    console.log(`  FAIL ${name}: ${err.message}`);
  }
}

function assert(cond, msg) {
  if (!cond) throw new Error(msg || 'assertion failed');
}

// ---------------------------------------------------------------------------
await check('token yok → 401 ve upstream çağrılmaz', async () => {
  const res = await worker.fetch(makeRequest('/mcp', { token: null }), env, {});
  assert(res.status === 401, `status=${res.status}`);
  assert(calls.length === 0, 'upstream çağrıldı');
  const body = await res.json();
  assert(body.error === 'unauthorized');
  assert(res.headers.get('www-authenticate')?.startsWith('Bearer'));
});

await check('yanlış token → 401', async () => {
  const res = await worker.fetch(makeRequest('/call', { token: 'yanlis-token-1234567890' }), env, {});
  assert(res.status === 401);
  assert(calls.length === 0);
});

await check('doğru token → 200 ve gövde aynen geçer', async () => {
  const res = await worker.fetch(makeRequest('/mcp'), env, {});
  assert(res.status === 200);
  assert(calls.length === 1);
  assert(calls[0].url === `${UPSTREAM}/mcp`);
  const body = await res.json();
  assert(body.from === 'upstream');
  assert(res.headers.get('x-upstream') === 'yes');
  assert(res.headers.get('x-bridge-ms') !== null);
});

await check('x-api-key başlığı da kabul edilir', async () => {
  const req = new Request('https://bridge.example.com/call', {
    method: 'POST', body: '{}', headers: { 'x-api-key': TOKEN, 'content-type': 'application/json' },
  });
  const res = await worker.fetch(req, env, {});
  assert(res.status === 200);
});

await check('query string upstream’e korunur', async () => {
  await worker.fetch(makeRequest('/call?x=1&y=2'), env, {});
  assert(calls[0].url === `${UPSTREAM}/call?x=1&y=2`, calls[0].url);
});

await check('allowlist dışı yol → 404, upstream çağrılmaz', async () => {
  for (const p of ['/api/state', '/api/packages', '/internal/../secret', '/mcp/../api/state', '/admin']) {
    const res = await worker.fetch(makeRequest(p), env, {});
    assert(res.status === 404, `${p} → ${res.status}`);
  }
  assert(calls.length === 0, 'upstream çağrıldı');
});

await check('sağlık yolu imzasız yalnızca köprü durumunu söyler, token sızdırmaz', async () => {
  for (const p of ['/health', '/healthz']) {
    const res = await worker.fetch(makeRequest(p, { token: null, method: 'GET' }), env, {});
    assert(res.status === 200, `${p} → ${res.status}`);
    const body = await res.json();
    assert(body.bridge === 'pc-agent-host-worker');
    assert(body.upstream_configured === true);
    assert(!JSON.stringify(body).includes(TOKEN), 'token sızdı');
  }
  assert(calls.length === 0, 'imzasız sağlık upstream çağırdı');
});

await check('kök yolu allowlist dışı → 404 (imzasız da tokenlı da)', async () => {
  const anon = await worker.fetch(makeRequest('/', { token: null, method: 'GET' }), env, {});
  assert(anon.status === 404, `imzasız / → ${anon.status}`);
  const auth = await worker.fetch(makeRequest('/', { method: 'GET' }), env, {});
  assert(auth.status === 404, `tokenlı / → ${auth.status}`);
  assert(calls.length === 0, 'upstream çağrıldı');
});

await check('tokenlı sağlık isteği upstream’e gider', async () => {
  const res = await worker.fetch(makeRequest('/health', { method: 'GET' }), env, {});
  assert(res.status === 200);
  assert(calls.length === 1 && calls[0].url === `${UPSTREAM}/health`);
});

await check('çift eğik çizgi ve nokta bölümleri sadeleşir', async () => {
  const res = await worker.fetch(makeRequest('//mcp'), env, {});
  assert(res.status === 200, `status=${res.status}`);
  assert(calls[0].url === `${UPSTREAM}/mcp`, calls[0].url);
});

await check('UPSTREAM yoksa 500 misconfigured', async () => {
  const res = await worker.fetch(makeRequest('/mcp'), { BRIDGE_TOKEN: TOKEN }, {});
  assert(res.status === 500);
  const body = await res.json();
  assert(body.error === 'misconfigured');
});

await check('UPSTREAM ftp ise 500 misconfigured', async () => {
  const res = await worker.fetch(makeRequest('/mcp'), { BRIDGE_TOKEN: TOKEN, UPSTREAM: 'ftp://x' }, {});
  assert(res.status === 500);
});

await check('upstream erişilemezse 502 + yapılandırılmış hata', async () => {
  nextUpstream = new Error('connect ECONNREFUSED');
  const res = await worker.fetch(makeRequest('/call'), env, {});
  assert(res.status === 502);
  const body = await res.json();
  assert(body.error === 'upstream_unreachable');
  assert(body.hint.includes('cloudflared') || body.hint.includes('PC'));
});

await check('istek başlıkları temizlenir, kimlik doğrulama geçer', async () => {
  const req = makeRequest('/call', { headers: { 'cf-connecting-ip': '1.2.3.4', 'x-forwarded-for': '9.9.9.9', 'x-custom': 'keep' } });
  await worker.fetch(req, env, {});
  const h = calls[0].init.headers;
  assert(!h.has('cf-connecting-ip'), 'cf-connecting-ip temizlenmedi');
  assert(!h.has('x-forwarded-for'), 'x-forwarded-for temizlenmedi');
  assert(h.get('x-custom') === 'keep');
  assert(h.get('authorization') === `Bearer ${TOKEN}`);
  assert(h.get('x-bridge') === 'pc-agent-host-worker');
});

await check('yönlendirmeler izlenmez (manual) — SSRF kapalı', async () => {
  await worker.fetch(makeRequest('/call'), env, {});
  assert(calls[0].init.redirect === 'manual', 'redirect manual değil');
});

await check('content-length sınırı aşılırsa 413 (gövde okunmadan)', async () => {
  const small = { ...env, MAX_BODY_MB: '1' };
  // undici Request 'content-length' başlığını otomatik ekler; pre-check'i sınamak için
  // worker.fetch'in beklediği minimal arayüzle bir stub istek veriyoruz.
  const stub = {
    url: 'https://bridge.example.com/call',
    method: 'POST',
    headers: new Headers({
      'content-length': String(2 * 1024 * 1024),
      authorization: `Bearer ${TOKEN}`,
      'content-type': 'application/json',
    }),
    body: null,
  };
  const res = await worker.fetch(stub, small, {});
  assert(res.status === 413, `status=${res.status}`);
  assert(calls.length === 0, 'upstream çağrıldı');
});

await check('content-length yoksa akış sayacı sınırı uygular (413)', async () => {
  const small = { ...env, MAX_BODY_MB: '1' };
  const big = 'y'.repeat(2 * 1024 * 1024);
  // gönderilecek gövdeyi bir stream'e sarıp content-length başlığını kaldır
  const stream = new ReadableStream({
    start(controller) { controller.enqueue(new TextEncoder().encode(big)); controller.close(); },
  });
  const req = new Request('https://bridge.example.com/call', {
    method: 'POST', body: stream, duplex: 'half',
    headers: { 'content-type': 'application/json', authorization: `Bearer ${TOKEN}` },
  });
  // undici Request content-length eklemez; worker gövdeyi sayarak kesmeli
  nextUpstream = async (url, init) => {
    // upstream gövdeyi tüketmeye çalışırken akış hatası alır
    const reader = init.body.getReader();
    for (;;) {
      const { done } = await reader.read();
      if (done) break;
    }
    return new Response('{}', { status: 200 });
  };
  const res = await worker.fetch(req, small, {});
  assert(res.status === 413, `status=${res.status}`);
});

await check('yanıt gövdesi olduğu gibi (stream) geçer; set-cookie silinir', async () => {
  nextUpstream = async () => new Response('akis-verisi', { status: 201, headers: { 'set-cookie': 'a=b', 'content-type': 'text/plain' } });
  const res = await worker.fetch(makeRequest('/mcp'), env, {});
  assert(res.status === 201);
  assert(res.headers.get('set-cookie') === null, 'set-cookie silinmedi');
  assert((await res.text()) === 'akis-verisi');
  assert(res.headers.get('x-content-type-options') === 'nosniff');
});

await check('GET /mcp upstream’e iletilir (405 upstream’den gelir)', async () => {
  nextUpstream = async () => new Response('{"error":"method_not_allowed"}', { status: 405, headers: { 'content-type': 'application/json' } });
  const res = await worker.fetch(makeRequest('/mcp', { method: 'GET' }), env, {});
  assert(res.status === 405);
  assert(calls[0].init.body === undefined, 'GET gövdesi gönderilmiş');
});

await check('timingSafeEqual uzunluk farkında da false döner', async () => {
  const res = await worker.fetch(makeRequest('/call', { token: TOKEN + 'x' }), env, {});
  assert(res.status === 401);
  const res2 = await worker.fetch(makeRequest('/call', { token: TOKEN.slice(0, -1) }), env, {});
  assert(res2.status === 401);
});

console.log(`\nWorker testleri: ${passed} geçti, ${failed} başarısız`);
process.exit(failed ? 1 : 0);
