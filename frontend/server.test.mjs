import assert from 'node:assert/strict'
import { Readable } from 'node:stream'
import test from 'node:test'
import { createHandler } from './server.mjs'

async function request(handler, method, url, body, headers = {}) {
  const input = Object.assign(Readable.from(body ? [Buffer.from(body)] : []), { method, url, headers })
  const output = {
    writeHead(status, headers) { Object.assign(this, { status, headers }) },
    end(content) { this.body = content?.toString() },
  }
  await handler(input, output)
  return output
}

test('customer proxy preserves the booking status and keeps auth headers out of the request', async () => {
  const token = 'f'.repeat(32)
  const path = `/api/customer/conversations/${token}/messages`
  const handler = createHandler('http://backend.test:8000', async (url, options) => {
    assert.equal(url.href, `http://backend.test:8000${path}`)
    assert.deepEqual(options.headers, { 'Content-Type': 'application/json' })
    assert.deepEqual(JSON.parse(options.body), { text: 'yes' })
    return new Response('{"detail":"Booking is pending verification."}', {
      status: 503, headers: { 'Retry-After': '2' },
    })
  })
  const response = await request(handler, 'POST', path, '{"text":"yes"}')
  assert.equal(response.status, 503)
  assert.equal(response.headers['Retry-After'], '2')
  assert.equal(JSON.parse(response.body).detail, 'Booking is pending verification.')
})

test('shipment errors are preserved and evaluator endpoints are not proxied', async () => {
  let calls = 0
  const handler = createHandler('http://backend.test:8000', async () => {
    calls++
    return new Response('{"detail":"Open failed delivery not found."}', { status: 404 })
  })
  const missing = await request(handler, 'POST', '/api/customer/conversations')
  assert.equal(missing.status, 404)
  assert.equal(JSON.parse(missing.body).detail, 'Open failed delivery not found.')
  const evaluator = await request(handler, 'POST', '/api/eval/conversations')
  assert.equal(evaluator.status, 404)
  assert.equal(calls, 1)
})

test('admin session cookies stay in ops and the customer update cursor is forwarded', async () => {
  const ops = '/api/ops/cases/42/takeover'
  const page = '/api/ops/cases?source=pilot&page=2&reason=ADDRESS_ISSUE'
  const login = '/api/ops/login'
  const sync = '/api/ops/sync'
  const scenarios = '/api/ops/scenarios'
  const scenarioCall = `${scenarios}/${'a'.repeat(32)}/call`
  const scenarioMessages = `${scenarios}/${'a'.repeat(32)}/messages`
  const scenarioUpdates = `${scenarios}/${'a'.repeat(32)}/updates?after=15`
  const updates = `/api/customer/conversations/${'f'.repeat(32)}/updates?after=12`
  const headers = { 'content-type': 'application/json', cookie: 'dellivery_ops=fake-session' }
  const session = 'dellivery_ops=fake-session; HttpOnly; SameSite=strict'
  const calls = []
  const handler = createHandler('http://backend.test:8000', async (url, options) => {
    calls.push([url.pathname + url.search, options.method, options.headers.Cookie])
    return new Response('{}', url.pathname === login ? { headers: { 'Set-Cookie': session } } : {})
  })
  assert.equal((await request(handler, 'POST', login, '{}', headers)).headers['Set-Cookie'], session)
  assert.equal((await request(handler, 'POST', ops, '{}', headers)).status, 200)
  assert.equal((await request(handler, 'POST', sync, '{}', headers)).status, 200)
  assert.equal((await request(handler, 'POST', scenarioCall, '{}', headers)).status, 200)
  assert.equal((await request(handler, 'POST', scenarios, '{"reason":"COD_NOT_READY"}', headers)).status, 200)
  assert.equal((await request(handler, 'POST', scenarioMessages, '{"text":"yes"}', headers)).status, 200)
  assert.equal((await request(handler, 'GET', scenarioUpdates, undefined, headers)).status, 200)
  assert.equal((await request(handler, 'GET', page, undefined, headers)).status, 200)
  assert.equal((await request(handler, 'GET', updates, undefined, headers)).status, 200)
  assert.equal((await request(handler, 'POST', ops, '{}', { 'content-type': 'text/plain' })).status, 415)
  assert.equal((await request(handler, 'POST', '/api/ops/cases/42', '{}', headers)).status, 404)
  assert.deepEqual(calls, [[login, 'POST', headers.cookie], [ops, 'POST', headers.cookie],
    [sync, 'POST', headers.cookie], [scenarioCall, 'POST', headers.cookie], [scenarios, 'POST', headers.cookie], [scenarioMessages, 'POST', headers.cookie],
    [scenarioUpdates, 'GET', headers.cookie], [page, 'GET', headers.cookie], [updates, 'GET', undefined]])
})

test('Costs and queue actions reach the authenticated ops API', async () => {
  const headers = { 'content-type': 'application/json', cookie: 'dellivery_ops=test' }
  const handler = createHandler('http://backend.test:8000', async (url, options) => {
    assert.equal(options.headers.Cookie, headers.cookie)
    return new Response(JSON.stringify({path: url.pathname + url.search}))
  })
  for (const [method, path] of [['GET', '/api/ops/brands'], ['POST', '/api/ops/brands'], ['GET', '/api/ops/costs?page=2&conversation=3'], ['POST', '/api/ops/costs/rates'], ['POST', '/api/ops/shipment/start']]) {
    const result = await request(handler, method, path, method === 'POST' ? '{}' : undefined, headers)
    assert.equal(result.status, 200)
    assert.equal(JSON.parse(result.body).path, path)
  }
})
