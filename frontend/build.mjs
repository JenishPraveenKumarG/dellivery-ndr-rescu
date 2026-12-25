import { copyFile, mkdir, readFile, readdir, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { build, context } from 'esbuild'

const root = fileURLToPath(new URL('.', import.meta.url))
const watch = process.argv.includes('--watch')
await mkdir(new URL('dist/', import.meta.url), { recursive: true })
await copyFile(new URL('index.html', import.meta.url), new URL('dist/index.html', import.meta.url))
await copyFile(new URL('ops.html', import.meta.url), new URL('dist/ops.html', import.meta.url))
const { PUBLIC_DEMO_USERNAME, PUBLIC_DEMO_PASSWORD } = process.env
if (Boolean(PUBLIC_DEMO_USERNAME) !== Boolean(PUBLIC_DEMO_PASSWORD)) {
  throw new Error('Set both public demo credentials to show them on the landing page.')
}
let opsDemoUser = PUBLIC_DEMO_USERNAME || ''
let opsDemoPass = PUBLIC_DEMO_PASSWORD || ''
if (!opsDemoPass) {
  try {
    const localEnv = await readFile(new URL('../.env.local', import.meta.url), 'utf8')
    const parsed = {}
    for (const line of localEnv.split(/\r?\n/)) {
      const trimmed = line.trim()
      if (!trimmed || trimmed.startsWith('#')) continue
      const idx = trimmed.indexOf('=')
      if (idx === -1) continue
      const key = trimmed.slice(0, idx).trim()
      if (key === 'OPS_ADMIN_USER' || key === 'OPS_ADMIN_PASSWORD') {
        parsed[key] = trimmed.slice(idx + 1).trim().replace(/^['"]|['"]$/g, '')
      }
    }
    if (parsed.OPS_ADMIN_PASSWORD) {
      opsDemoUser = parsed.OPS_ADMIN_USER || 'admin'
      opsDemoPass = parsed.OPS_ADMIN_PASSWORD
    }
  } catch {
    // Optional local env file for sandbox demo convenience.
  }
}
const htmlEntities = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }
const escapeHtml = value => value.replace(/[&<>"']/g, character => htmlEntities[character])
const demoAccess = PUBLIC_DEMO_USERNAME
  ? `<aside class="demo-access demo-credentials" aria-labelledby="demo-credentials-title">
            <h2 id="demo-credentials-title">Hackathon demo login</h2>
            <dl>
              <div><dt>Username</dt><dd><code>${escapeHtml(PUBLIC_DEMO_USERNAME)}</code></dd></div>
              <div><dt>Password</dt><dd><code>${escapeHtml(PUBLIC_DEMO_PASSWORD)}</code></dd></div>
            </dl>
          </aside>`
  : '<p class="demo-access">Judging the demo? Sign in with the username and password included with the submission.</p>'
const landing = await readFile(new URL('start.html', import.meta.url), 'utf8')
await writeFile(new URL('dist/start.html', import.meta.url), landing.replace('<!-- demo-credentials -->', () => demoAccess))
await mkdir(new URL('dist/assets/', import.meta.url), { recursive: true })
const images = await readdir(new URL('assets/', import.meta.url))
for (const image of images.filter(name => /^landing-[a-z-]+\.jpg$/.test(name))) {
  await copyFile(new URL(`assets/${image}`, import.meta.url), new URL(`dist/assets/${image}`, import.meta.url))
}

const options = {
  absWorkingDir: root,
  entryPoints: { chat: 'src/main.tsx', ops: 'src/ops.tsx', landing: 'src/landing.css' },
  outdir: 'dist/assets',
  bundle: true,
  minify: !watch,
  sourcemap: watch,
  target: 'es2020',
  define: {
    __DEMO_USERNAME__: JSON.stringify(opsDemoUser),
    __DEMO_PASSWORD__: JSON.stringify(opsDemoPass),
  },
  logLevel: 'info',
}
if (watch) {
  const builder = await context(options)
  await builder.watch()
} else {
  await build(options)
}
