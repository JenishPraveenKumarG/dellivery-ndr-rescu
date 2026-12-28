import { readFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { pathToFileURL } from 'node:url'

const assets = new Map([
  ['/', ['index.html', 'text/html; charset=utf-8']],
  ['/architecture', ['architecture.html', 'text/html; charset=utf-8']],
  ['/assets/architecture.css', ['assets/architecture.css', 'text/css; charset=utf-8']],
  ['/chat', ['chat.html', 'text/html; charset=utf-8']],
  ['/ops', ['ops.html', 'text/html; charset=utf-8']],
  ['/assets/chat.js', ['assets/chat.js', 'text/javascript; charset=utf-8']],
  ['/assets/chat.css', ['assets/chat.css', 'text/css; charset=utf-8']],
  ['/assets/ops.js', ['assets/ops.js', 'text/javascript; charset=utf-8']],
  ['/assets/ops.css', ['assets/ops.css', 'text/css; charset=utf-8']],
  ['/assets/landing.css', ['assets/landing.css', 'text/css; charset=utf-8']],
])
const chatRoute = /^\/api\/customer\/conversations(?:\/[a-f0-9]{32}\/messages)?$/
const chatUpdates = /^\/api\/customer\/conversations\/[a-f0-9]{32}\/updates$/
const opsRead = /^\/api\/ops\/(?:brands|overview|audit(?:\/\d+)?|costs|shipment|cases(?:\/\d+)?|scenarios\/[a-f0-9]{32}\/updates)$/
const opsWrite = /^\/api\/ops\/(?:brands|login|logout|shipment\/start|costs\/rates|sync|cases\/\d+\/(?:takeover|messages|check-delivery|local-outcome|approve-address)|scenarios(?:\/[a-f0-9]{32}\/(?:messages|call))?)$/
const maxBodyBytes = 4096

function json(response, status, detail) {
  response.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' })
  response.end(JSON.stringify({ detail }))
}

export function createHandler(backendUrl, upstreamFetch = fetch) {
  const backend = new URL(backendUrl)
  if (!['http:', 'https:'].includes(backend.protocol) || backend.username || backend.password) {
    throw new Error('BACKEND_URL must be an HTTP or HTTPS URL without credentials.')
  }

  return async function handler(request, response) {
    const path = (request.url || '/').split('?')[0]
    const get = request.method === 'GET'
    const post = request.method === 'POST'
    const isOps = (get && opsRead.test(path)) || (post && opsWrite.test(path))
    if (isOps || (post && chatRoute.test(path)) || (get && chatUpdates.test(path))) {
      if (isOps && post && request.headers?.['content-type']?.split(';')[0] !== 'application/json') {
        json(response, 415, 'Send the request as JSON.')
        return
      }
      const chunks = []
      let length = 0
      try {
        for await (const chunk of request) {
          length += chunk.length
          if (length > maxBodyBytes) {
            json(response, 413, 'Message is too large.')
            return
          }
          chunks.push(chunk)
        }
        const body = chunks.length ? Buffer.concat(chunks) : undefined
        const url = new URL(path, backend)
        if (get && (isOps || chatUpdates.test(path))) url.search = request.url.slice(path.length)
        const headersOut = { 'Content-Type': 'application/json' }
        if (isOps && request.headers?.cookie) headersOut.Cookie = request.headers.cookie
        const upstream = await upstreamFetch(url, {
          method: request.method,
          headers: headersOut,
          body,
          redirect: 'error',
          signal: AbortSignal.timeout(50_000),
        })
        const result = Buffer.from(await upstream.arrayBuffer())
        const headers = { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' }
        const session = isOps && upstream.headers.get('Set-Cookie')
        if (session) headers['Set-Cookie'] = session
        const retryAfter = upstream.headers.get('Retry-After')
        if (retryAfter) headers['Retry-After'] = retryAfter
        response.writeHead(upstream.status, headers)
        response.end(result)
      } catch {
        json(response, 502, 'Could not connect to delivery support.')
      }
      return
    }

    const asset = assets.get(path) || (/^\/assets\/landing-[a-z-]+\.jpg$/.test(path) && [path.slice(1), 'image/jpeg'])
    if (!asset || !['GET', 'HEAD'].includes(request.method)) {
      json(response, 404, 'Not Found')
      return
    }
    try {
      const file = await readFile(new URL(`dist/${asset[0]}`, import.meta.url))
      response.writeHead(200, { 'Content-Type': asset[1], 'Content-Length': file.length })
      response.end(request.method === 'HEAD' ? undefined : file)
    } catch {
      json(response, 503, 'Frontend assets are missing. Run npm run build.')
    }
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const host = process.env.HOST || '127.0.0.1'
  const port = Number(process.env.PORT || '5173')
  const backend = process.env.BACKEND_URL || 'http://127.0.0.1:8000'
  createServer(createHandler(backend)).listen(port, host, () => {
    console.log(`Dellivery chat: http://${host}:${port}`)
  })
}
