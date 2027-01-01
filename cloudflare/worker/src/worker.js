/**
 * pc-agent-host Cloudflare Worker köprüsü.
 *
 * Görev: bulut ajanından gelen istekleri Bearer token ile doğrulayıp PC'deki
 * agent_host'a (cloudflared tüneline bağlı origin) iletmek.
 *
 * Env (Cloudflare → Workers → Settings → Variables and Secrets):
 *   UPSTREAM      örn. https://pc-agent.example.com  (cloudflared'ın yayınladığı origin)
 *   BRIDGE_TOKEN  ajanın ve PC'nin paylaştığı uzun rastgele sır (Bearer)
 *   ALLOWED_PATHS (opsiyonel) varsayılan: /mcp,/call,/tools,/health,/healthz
 *   MAX_BODY_MB   (opsiyonel) varsayılan 100 (Cloudflare edge sınırı: Free/Pro 100 MB)
 *
 * Davranış:
 *  - Token sabit zamanlı karşılaştırılır; yanlış/eksik token 401.
 *  - Yalnızca allowlist yollar upstream'e gider; `..` içeren yollar, `/api/packages` gibi
 *    odanın kendi yolları ve mutlak URL'ler (/call?url=...) engellenir → SSRF kapalı.
 *  - Yanıt gövdesi buffer'lanmaz (streaming pass-through) → MCP/SSE kesilmez.
 *  - Token loglanmaz; hata yanıtları yapılandırılmıştır.
 */

const DEFAULT_ALLOWED = ['/mcp', '/call', '/tools', '/health', '/healthz'];

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const path = normalizePath(url.pathname);

    if (!isAllowed(path, env)) {
      return json({ error: 'not_found', message: 'Bu köprü yalnızca MCP/REST araç uçlarını yayınlar.' }, 404);
    }

    if (!isAuthorized(request, env)) {
      // Sağlık/karşılama yolları token'sız yalnızca KÖPRÜ durumunu söyler; upstream'e
      // dokunmaz ve hiçbir PC bilgisi döndürmez. Tokenlı istek aşağıda proxy'lenir.
      if (['/', '/health', '/healthz'].includes(path)) {
        return json({
          ok: true,
          bridge: 'pc-agent-host-worker',
          upstream_configured: Boolean(env.UPSTREAM),
          note: 'Ayrıntılı sağlık ve araç uçları için Bearer token gerekir.',
        });
      }
      return json(
        { error: 'unauthorized', message: 'Geçersiz veya eksik token.' },
        401,
        { 'WWW-Authenticate': 'Bearer realm="pc-agent-host"' },
      );
    }

    if (!env.UPSTREAM) {
      return json({ error: 'misconfigured', message: 'UPSTREAM tanımlı değil.' }, 500);
    }

    // SSRF guard: upstream daima env'den gelir; istekteki hiçbir alan hedefi değiştiremez.
    let upstreamUrl;
    try {
      upstreamUrl = new URL(env.UPSTREAM);
    } catch {
      return json({ error: 'misconfigured', message: 'UPSTREAM geçerli bir URL değil.' }, 500);
    }
    if (!['http:', 'https:'].includes(upstreamUrl.protocol)) {
      return json({ error: 'misconfigured', message: 'UPSTREAM yalnızca http/https olabilir.' }, 500);
    }

    const maxBytes = Number(env.MAX_BODY_MB || 100) * 1024 * 1024;
    const clen = Number(request.headers.get('content-length') || 0);
    if (clen && clen > maxBytes) {
      return json({ error: 'payload_too_large', message: 'İstek gövdesi sınırı aştı.' }, 413);
    }

    // content-length yoksa (chunked) gövdeyi sayarak sınırı uygularız.
    let overflow = false;
    const bodyStream = ['GET', 'HEAD'].includes(request.method)
      ? undefined
      : limitedStream(request.body, maxBytes, () => { overflow = true; });

    const target = new URL(path + url.search, upstreamUrl);
    const headers = new Headers(request.headers);
    headers.delete('host');
    headers.delete('cf-connecting-ip');
    headers.delete('cf-ipcountry');
    headers.delete('x-forwarded-for');
    headers.set('x-bridge', 'pc-agent-host-worker');
    headers.set('x-forwarded-host', url.host);
    // İstemcinin Authorization başlığı aynen geçer (token hem köprüde hem PC'de doğrulanır).

    const init = {
      method: request.method,
      headers,
      redirect: 'manual',
      body: bodyStream,
    };

    let upstream;
    const started = Date.now();
    try {
      upstream = await fetch(target.toString(), init);
    } catch (err) {
      if (overflow) {
        return json({ error: 'payload_too_large', message: 'İstek gövdesi sınırı aştı (akış sayacı).' }, 413);
      }
      return json(
        {
          error: 'upstream_unreachable',
          message: `PC agent_host erişilemedi: ${err && err.message ? err.message : String(err)}`,
          hint: 'PC açık mı, agent_host çalışıyor mu, cloudflared tüneli bağlı mı?',
          target: `${upstreamUrl.origin}${path}`,
        },
        502,
      );
    }

    // Akış sayacı sınırı aştıysa (gövde okunurken) net bir 413 dön.
    if (overflow) {
      return json({ error: 'payload_too_large', message: 'İstek gövdesi sınırı aştı (akış sayacı).' }, 413);
    }
    // fetch bazen gövde hatasında status=0 (opaque) döndürebilir; Response kurucusu
    // 200-599 dışını kabul etmez, bu yüzden burada 502'ye çeviriyoruz.
    if (!upstream || typeof upstream.status !== 'number' || upstream.status < 200 || upstream.status > 599) {
      return json({
        error: 'upstream_bad_gateway',
        message: 'PC agent_host geçersiz yanıt döndürdü (status 0 / aralık dışı).',
        hint: 'İstek gövdesi kesilmiş olabilir; agent_host loglarını kontrol et.',
      }, 502);
    }

    // Yanıtı buffer'lamadan geri aktar (streaming pass-through).
    const respHeaders = new Headers(upstream.headers);
    respHeaders.delete('set-cookie');
    respHeaders.set('x-bridge-ms', String(Date.now() - started));
    if (!respHeaders.has('x-content-type-options')) respHeaders.set('x-content-type-options', 'nosniff');
    return new Response(upstream.body, {
      status: upstream.status,
      statusText: upstream.statusText,
      headers: respHeaders,
    });
  },
};

/** Byte-counting pass-through: akışı buffer'lamadan sayar, sınırı aşınca akışı keser. */
function limitedStream(body, maxBytes, onOverflow) {
  if (!body) return undefined;
  const reader = body.getReader();
  let seen = 0;
  return new ReadableStream({
    async pull(controller) {
      const { done, value } = await reader.read();
      if (done) {
        controller.close();
        return;
      }
      seen += value.byteLength;
      if (seen > maxBytes) {
        onOverflow();
        controller.error(new Error('payload_too_large'));
        try { await reader.cancel('payload_too_large'); } catch { /* ignore */ }
        return;
      }
      controller.enqueue(value);
    },
    cancel(reason) {
      return reader.cancel(reason);
    },
  });
}

function normalizePath(pathname) {
  // ARDIŞIK eğik çizgileri ve `/./` bölümlerini sadeleştir; `..` görürsek isteği reddedeceğiz.
  let p = pathname.replace(/\/{2,}/g, '/').replace(/\/\.\//g, '/');
  if (p.length > 1 && p.endsWith('/') && p !== '/') p = p.slice(0, -1);
  return p;
}

function isAllowed(path, env) {
  if (path.includes('..') || path.includes('%2e') || path.includes('\\')) return false;
  const allowed = (env.ALLOWED_PATHS || DEFAULT_ALLOWED.join(','))
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  return allowed.includes(path);
}

function isAuthorized(request, env) {
  const expected = env.BRIDGE_TOKEN;
  if (!expected) return false;
  const auth = request.headers.get('authorization') || '';
  let provided = '';
  if (auth.toLowerCase().startsWith('bearer ')) provided = auth.slice(7).trim();
  if (!provided) provided = request.headers.get('x-api-key') || '';
  if (!provided) return false;
  return timingSafeEqual(provided, expected);
}

/** Sabit zamanlı karşılaştırma (uzunluk farkı da sabit zaman emsaline katılır). */
function timingSafeEqual(a, b) {
  const enc = new TextEncoder();
  const ab = enc.encode(a);
  const bb = enc.encode(b);
  const len = Math.max(ab.length, bb.length);
  let diff = ab.length ^ bb.length;
  for (let i = 0; i < len; i++) {
    diff |= (ab[i] ?? 0) ^ (bb[i] ?? 0);
  }
  return diff === 0;
}

function json(obj, status = 200, extra = {}) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store', ...extra },
  });
}
