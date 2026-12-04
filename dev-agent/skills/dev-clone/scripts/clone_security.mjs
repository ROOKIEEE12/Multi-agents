import crypto from 'node:crypto';
import dns from 'node:dns/promises';
import dnsCb from 'node:dns';
import http from 'node:http';
import https from 'node:https';
import net from 'node:net';
import path from 'node:path';

const BLOCKED_HOSTNAMES = new Set([
  'localhost',
  'localhost.localdomain',
  'ip6-localhost',
  'ip6-loopback',
  'metadata.google.internal',
]);

/**
 * Check whether an IPv4 or IPv6 address belongs to private, loopback,
 * link-local, carrier-grade NAT, or special-use ranges.
 */
export function isPrivateOrReservedIp(rawIp) {
  if (!rawIp || typeof rawIp !== 'string') return true;
  let ip = rawIp.trim().toLowerCase();
  const zoneIdx = ip.indexOf('%');
  if (zoneIdx !== -1) ip = ip.slice(0, zoneIdx);

  if (ip.startsWith('::ffff:')) {
    ip = ip.slice(7);
  }

  const version = net.isIP(ip);
  if (version === 4) {
    const parts = ip.split('.').map((n) => Number(n));
    if (parts.length !== 4 || parts.some((n) => Number.isNaN(n) || n < 0 || n > 255)) {
      return true;
    }
    const [a, b] = parts;
    if (a === 0) return true; // 0.0.0.0/8
    if (a === 10) return true; // 10.0.0.0/8
    if (a === 127) return true; // 127.0.0.0/8 loopback
    if (a === 169 && b === 254) return true; // 169.254.0.0/16 link-local / cloud metadata
    if (a === 172 && b >= 16 && b <= 31) return true; // 172.16.0.0/12
    if (a === 192 && b === 168) return true; // 192.168.0.0/16
    if (a === 100 && b >= 64 && b <= 127) return true; // 100.64.0.0/10 CGNAT
    if (a >= 224) return true; // multicast / reserved
    return false;
  }

  if (version === 6) {
    if (ip === '::' || ip === '::1') return true;
    if (ip.startsWith('::')) return true; // deprecated IPv4-compatible / unspecified ::/96
    if (ip.startsWith('fc') || ip.startsWith('fd')) return true; // fc00::/7 ULA
    if (ip.startsWith('fe8') || ip.startsWith('fe9') || ip.startsWith('fea') || ip.startsWith('feb')) {
      return true; // fe80::/10 link-local
    }
    if (ip.startsWith('fec') || ip.startsWith('fed') || ip.startsWith('fee') || ip.startsWith('fef')) {
      return true; // fec0::/10 deprecated site-local
    }
    if (ip.startsWith('64:ff9b:')) return true; // NAT64
    if (ip.startsWith('100::')) return true; // discard-only 100::/64
    if (ip.startsWith('ff')) return true; // multicast
    return false;
  }

  return true;
}

function isLoopbackHost(host) {
  const clean = host.toLowerCase();
  return clean === 'localhost' || clean === '127.0.0.1' || clean === '::1' || clean === '[::1]';
}

/**
 * Validate URL syntax, protocol (http/https only), and SSRF host rules.
 * Loopback hosts are allowed only when allowLocalTest is explicitly true.
 */
export function validateTargetUrl(rawUrl, { allowLocalTest = false } = {}) {
  let parsed;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return { ok: false, reason: 'INVALID_URL', parsed: null };
  }

  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return { ok: false, reason: `UNSUPPORTED_PROTOCOL:${parsed.protocol}`, parsed: null };
  }

  const host = parsed.hostname.toLowerCase();
  if (allowLocalTest && isLoopbackHost(host)) {
    return { ok: true, reason: 'ALLOWED_LOCAL_TEST', parsed };
  }

  if (
    BLOCKED_HOSTNAMES.has(host) ||
    host.endsWith('.local') ||
    host.endsWith('.internal') ||
    host.endsWith('.localhost')
  ) {
    return { ok: false, reason: `SSRF_BLOCKED_HOST:${host}`, parsed: null };
  }

  const cleanHost = host.startsWith('[') && host.endsWith(']') ? host.slice(1, -1) : host;
  if (net.isIP(cleanHost) && isPrivateOrReservedIp(cleanHost)) {
    return { ok: false, reason: `SSRF_PRIVATE_IP:${cleanHost}`, parsed: null };
  }

  return { ok: true, reason: 'OK', parsed };
}

/**
 * Resolve DNS for hostname, reject private/reserved IP targets (anti-DNS-rebinding),
 * and return validated IP address strings.
 */
export async function assertPublicDnsResolution(parsedUrl, { allowLocalTest = false } = {}) {
  const host = parsedUrl.hostname.toLowerCase();
  const cleanHost = host.startsWith('[') && host.endsWith(']') ? host.slice(1, -1) : host;
  if (allowLocalTest && isLoopbackHost(cleanHost)) {
    return [cleanHost === 'localhost' ? '127.0.0.1' : cleanHost];
  }
  if (net.isIP(cleanHost)) {
    if (isPrivateOrReservedIp(cleanHost)) {
      throw new Error(`SSRF_PRIVATE_IP:${cleanHost}`);
    }
    return [cleanHost];
  }
  const records = await dns.lookup(cleanHost, { all: true });
  if (!records.length) {
    throw new Error(`DNS_UNRESOLVED:${cleanHost}`);
  }
  for (const rec of records) {
    if (isPrivateOrReservedIp(rec.address)) {
      throw new Error(`SSRF_DNS_PRIVATE_IP:${cleanHost}->${rec.address}`);
    }
  }
  return records.map((r) => r.address);
}

/**
 * Perform one HTTP(S) hop with a custom DNS lookup hook that rejects private/reserved IPs
 * right at socket connect time, preventing DNS-rebinding TOCTOU.
 */
function requestWithPinnedLookup(targetUrl, method, reqHeaders, postBody, { allowLocalTest = false, timeoutMs = 20000 } = {}) {
  return new Promise((resolve, reject) => {
    const parsed = new URL(targetUrl);
    const transport = parsed.protocol === 'https:' ? https : http;
    const isAllowedLoopback = allowLocalTest && isLoopbackHost(parsed.hostname);

    const safeLookup = (hostname, options, cb) => {
      // Node 20+ may pass { all: true } or expect (err, address, family)
      const wantsAll = typeof options === 'object' && options !== null && options.all === true;
      dnsCb.lookup(hostname, options, (err, address, family) => {
        if (err) return cb(err);
        if (wantsAll && Array.isArray(address)) {
          for (const rec of address) {
            if (!isAllowedLoopback && isPrivateOrReservedIp(rec.address)) {
              return cb(new Error(`SSRF_SOCKET_IP:${hostname}->${rec.address}`));
            }
          }
          return cb(null, address);
        }
        if (!isAllowedLoopback && isPrivateOrReservedIp(address)) {
          return cb(new Error(`SSRF_SOCKET_IP:${hostname}->${address}`));
        }
        return cb(null, address, family);
      });
    };

    const cleanHeaders = {};
    for (const [k, v] of Object.entries(reqHeaders || {})) {
      const kl = k.toLowerCase();
      if (kl === 'host' || kl === 'connection' || kl === 'content-length') continue;
      cleanHeaders[k] = v;
    }

    const req = transport.request(
      parsed,
      {
        method: method || 'GET',
        headers: cleanHeaders,
        lookup: safeLookup,
        timeout: timeoutMs,
      },
      (res) => {
        const chunks = [];
        res.on('data', (chunk) => chunks.push(chunk));
        res.on('end', () => {
          const headers = {};
          for (const [k, v] of Object.entries(res.headers || {})) {
            const kl = k.toLowerCase();
            if (kl === 'transfer-encoding' || kl === 'connection' || kl === 'content-encoding' || kl === 'content-length') {
              // Wait: keep content-encoding only if body stays compressed; Node does not decompress
              continue;
            }
            headers[k] = Array.isArray(v) ? v.join(', ') : String(v);
          }
          if (res.headers['content-encoding']) {
            headers['content-encoding'] = String(res.headers['content-encoding']);
          }
          resolve({
            status: res.statusCode || 200,
            headers,
            body: Buffer.concat(chunks),
          });
        });
      }
    );

    req.on('timeout', () => {
      req.destroy(new Error(`REQUEST_TIMEOUT:${targetUrl}`));
    });
    req.on('error', reject);

    if (postBody && postBody.length > 0 && method !== 'GET' && method !== 'HEAD') {
      req.write(postBody);
    }
    req.end();
  });
}

/**
 * Install Playwright context-level network route guard enforcing SSRF, protocol,
 * redirect-chain, subresource, and socket-connect anti-DNS-rebinding checks.
 */
export async function installSafeNetworkGuard(context, { allowLocalTest = false, timeoutMs = 25000 } = {}) {
  await context.route('**/*', async (route) => {
    const req = route.request();
    const rawUrl = req.url();

    if (rawUrl.startsWith('data:') || rawUrl.startsWith('blob:') || rawUrl === 'about:blank') {
      return route.continue();
    }

    const initialCheck = validateTargetUrl(rawUrl, { allowLocalTest });
    if (!initialCheck.ok) {
      return route.abort('blockedbyclient');
    }

    try {
      await assertPublicDnsResolution(initialCheck.parsed, { allowLocalTest });
      const res = await requestWithPinnedLookup(
        rawUrl,
        req.method(),
        req.headers(),
        req.postDataBuffer(),
        { allowLocalTest, timeoutMs }
      );

      // Re-validate redirect target synchronously before Chromium ever follows Location
      if (res.status >= 300 && res.status < 400 && res.headers.location) {
        const nextUrl = new URL(res.headers.location, rawUrl).toString();
        const redirCheck = validateTargetUrl(nextUrl, { allowLocalTest });
        if (!redirCheck.ok) {
          return route.abort('blockedbyclient');
        }
        await assertPublicDnsResolution(redirCheck.parsed, { allowLocalTest });
      }

      const noBody = res.status === 204 || res.status === 304 || (res.status >= 300 && res.status < 400);
      return route.fulfill({
        status: res.status,
        headers: res.headers,
        body: noBody ? undefined : res.body,
      });
    } catch {
      return route.abort('blockedbyclient');
    }
  });
}

const ALLOWED_ASSET_DIRS = new Set(['fonts', 'images', 'videos', 'lottie', 'styles', 'misc']);

/**
 * Derive a deterministic, traversal-safe local file path strictly inside <outDir>/assets/<subDir>/.
 */
export function resolveSafeAssetPath(outDir, subDir, sourceUrl, fallbackExt = '.bin') {
  const safeSubDir = ALLOWED_ASSET_DIRS.has(subDir) ? subDir : 'misc';
  const assetsRoot = path.resolve(outDir, 'assets');
  const targetDir = path.resolve(assetsRoot, safeSubDir);

  let rawBase = 'asset';
  let ext = fallbackExt;
  try {
    const u = new URL(sourceUrl);
    const base = path.posix.basename(u.pathname || '') || 'asset';
    const parsedExt = path.posix.extname(base).toLowerCase();
    if (/^\.[a-z0-9]{1,8}$/.test(parsedExt)) {
      ext = parsedExt;
    }
    rawBase = path.posix.basename(base, parsedExt) || 'asset';
  } catch {
    rawBase = 'asset';
  }

  const slug =
    rawBase
      .replace(/[^a-zA-Z0-9_-]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 48) || 'asset';
  const hash = crypto.createHash('sha256').update(String(sourceUrl)).digest('hex').slice(0, 12);
  const fileName = `${slug}-${hash}${ext}`;
  const resolved = path.resolve(targetDir, fileName);

  if (!resolved.startsWith(assetsRoot + path.sep)) {
    throw new Error(`PATH_TRAVERSAL_BLOCKED:${resolved}`);
  }

  return {
    absolutePath: resolved,
    relativePath: path.posix.join('assets', safeSubDir, fileName),
  };
}

/**
 * Detect CAPTCHA, anti-bot interstitials, or gated login walls without attempting bypasses.
 */
export function detectAntiBotChallenge({ status = 200, title = '', htmlSnippet = '' } = {}) {
  const t = String(title || '').toLowerCase();
  const body = String(htmlSnippet || '').toLowerCase();

  const markers = [
    { name: 'CLOUDFLARE_CHALLENGE', test: () => t.includes('just a moment') || body.includes('cf-turnstile') || body.includes('/cdn-cgi/challenge-platform') },
    { name: 'RECAPTCHA_GATE', test: () => body.includes('g-recaptcha') || body.includes('recaptcha/api.js') },
    { name: 'HCAPTCHA_GATE', test: () => body.includes('h-captcha') || body.includes('hcaptcha.com/1/api.js') },
    { name: 'BOT_BLOCK_STATUS', test: () => (status === 403 || status === 429) && (body.includes('verify you are human') || body.includes('access denied') || body.includes('attention required')) },
  ];

  for (const m of markers) {
    if (m.test()) {
      return { blocked: true, reason: m.name };
    }
  }
  return { blocked: false, reason: null };
}
