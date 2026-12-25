import { copyFile, mkdir } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { build, context } from 'esbuild'

const root = fileURLToPath(new URL('.', import.meta.url))
const watch = process.argv.includes('--watch')
await mkdir(new URL('dist/', import.meta.url), { recursive: true })
await copyFile(new URL('index.html', import.meta.url), new URL('dist/index.html', import.meta.url))
await copyFile(new URL('ops.html', import.meta.url), new URL('dist/ops.html', import.meta.url))
await copyFile(new URL('start.html', import.meta.url), new URL('dist/start.html', import.meta.url))

const options = {
  absWorkingDir: root,
  entryPoints: { chat: 'src/main.tsx', ops: 'src/ops.tsx' },
  outdir: 'dist/assets',
  bundle: true,
  minify: !watch,
  sourcemap: watch,
  target: 'es2020',
  logLevel: 'info',
}
if (watch) {
  const builder = await context(options)
  await builder.watch()
} else {
  await build(options)
}
