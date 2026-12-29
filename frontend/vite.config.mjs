import { existsSync, readFileSync } from 'node:fs'
import { parseEnv } from 'node:util'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

const template = new URL('../.env.example', import.meta.url)
const localFile = new URL('../.env', import.meta.url)
const settings = {
  ...parseEnv(readFileSync(template, 'utf8')),
  ...(existsSync(localFile) ? parseEnv(readFileSync(localFile, 'utf8')) : {}),
  ...process.env,
}

function setting(name) {
  const value = settings[name]?.trim()
  if (!value) throw new Error(`Set ${name} in the OpenTrail .env file.`)
  return value
}

function port(name) {
  const value = Number(setting(name))
  if (!Number.isInteger(value) || value < 1 || value > 65535) {
    throw new Error(`${name} must be between 1 and 65535.`)
  }
  return value
}

function publicOrigin(name) {
  const url = new URL(setting(name))
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password ||
      url.pathname !== '/' || url.search || url.hash) {
    throw new Error(`${name} must be an HTTP or HTTPS origin.`)
  }
  return url.origin
}

const apiHost = setting('UVICORN_HOST')
const apiAddress = apiHost.includes(':') ? `[${apiHost}]` : apiHost
const proxy = { '/api': `http://${apiAddress}:${port('UVICORN_PORT')}` }
const host = setting('OPENTRAIL_WEB_HOST')

export default defineConfig({
  plugins: [react(), tailwindcss()],
  envDir: false,
  define: {
    __GITHUB_WEB_URL__: JSON.stringify(publicOrigin('OPENTRAIL_GITHUB_WEB_URL')),
    __GITHUB_AVATAR_URL__: JSON.stringify(publicOrigin('OPENTRAIL_GITHUB_AVATAR_URL')),
  },
  server: { host, port: port('OPENTRAIL_WEB_PORT'), strictPort: true, proxy },
  preview: { host, port: port('OPENTRAIL_PREVIEW_PORT'), strictPort: true, proxy },
})
