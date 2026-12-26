import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { mkdtemp, mkdir, copyFile, writeFile, readFile, symlink, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

test('only explicit public demo credentials can enter the browser build', async t => {
  const root = await mkdtemp(join(tmpdir(), 'delivery-build-'))
  t.after(() => rm(root, { recursive: true, force: true }))
  const frontend = join(root, 'frontend')
  await mkdir(frontend)
  for (const name of ['build.mjs', 'index.html', 'ops.html', 'start.html', 'architecture.html']) {
    await copyFile(new URL(name, import.meta.url), join(frontend, name))
  }
  for (const name of ['assets', 'src', 'node_modules']) {
    await symlink(fileURLToPath(new URL(name, import.meta.url)), join(frontend, name))
  }
  await writeFile(join(root, '.env.local'), 'OPS_ADMIN_PASSWORD=local-private-sentinel')
  const env = { PATH: process.env.PATH, OPS_ADMIN_PASSWORD: 'server-private-sentinel', TMS_API_KEY: 'tms-private-sentinel' }
  const build = extra => spawnSync(process.execPath, ['build.mjs'], { cwd: frontend, env: { ...env, ...extra } })
  const demo = { PUBLIC_DEMO_USERNAME: 'judge-test', PUBLIC_DEMO_PASSWORD: 'demo-test-only' }
  assert.notEqual(build({ PUBLIC_DEMO_USERNAME: demo.PUBLIC_DEMO_USERNAME }).status, 0)
  for (const settings of [demo, {}]) {
    assert.equal(build(settings).status, 0)
    for (const path of ['index.html', 'assets/ops.js']) {
      const content = await readFile(join(frontend, 'dist', path), 'utf8')
      assert.doesNotMatch(content, /private-sentinel/)
      for (const value of Object.values(demo)) {
        assert.equal(content.includes(value), settings === demo)
      }
    }
  }
})
