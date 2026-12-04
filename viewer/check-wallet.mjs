// The page receives an injected read-only RPC bridge. Only the external fixture sends setup transactions.
import assert from 'node:assert/strict'
import { mkdir, readFile } from 'node:fs/promises'
import { dirname, join, resolve } from 'node:path'
import { chromium } from 'playwright-core'
import { preview } from 'vite'
import { createPublicClient } from 'viem'
import { ipc } from 'viem/node'

const [file, socket, stage] = process.argv.slice(2)
const m = JSON.parse(await readFile(file)), folder = dirname(file)
const owner = m.safeLocal?.owners[0] || m.treasury
const client = createPublicClient({ transport: ipc(socket, { retryCount: 0, timeout: 4000 }), cacheTime: 0 })
const connection = await client.transport.getRpcClient()
assert.equal(await client.getChainId(), 31337)
const allowed = new Set(['eth_getBlockByNumber', 'eth_getCode', 'eth_getStorageAt', 'eth_getTransactionReceipt',
  'eth_getTransactionByHash', 'eth_call', 'eth_getTransactionCount'])
const previewServer = await preview({ preview: { host: '127.0.0.1', port: 0 }, logLevel: 'error' })
const url = 'http://127.0.0.1:' + previewServer.httpServer.address().port
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH, headless: true })
const page = await browser.newPage()
page.setDefaultTimeout(7000)
const violations = [], errors = []
let step = 'open preview', lastRpc = ''
try {
  let revertNext = false
  page.on('pageerror', error => errors.push(error.name))
  page.on('console', msg => { if (msg.type() === 'error') errors.push('console error') })
  await page.route('**/*', route => {
    if (new URL(route.request().url()).origin === url) return route.continue()
    violations.push('unexpected network request'); return route.abort()
  })
  await page.exposeFunction('readFixture', async ({ method, params }) => {
    if (!allowed.has(method)) { violations.push(method); throw Error('unexpected method') }
    if (revertNext && method === 'eth_call' && params[0].from) {
      revertNext = false
      return { fixtureRevert: true }
    }
    lastRpc = method
    return client.request({ method, params })
  })
  await page.addInitScript(({ owner }) => {
    const events = new Map()
    const state = { accounts: [], chain: '0x7a69', reject: true }
    window.fixtureEvent = (event, value) => {
      if (event === 'accountsChanged') state.accounts = value
      if (event === 'chainChanged') state.chain = value
      for (const cb of events.get(event) || []) cb(value)
    }
    window.ethereum = {
      on(event, cb) { if (!events.has(event)) events.set(event, new Set()); events.get(event).add(cb) },
      removeListener(event, cb) { events.get(event)?.delete(cb) },
      async request(request) {
        if (request.method === 'wallet_requestPermissions') throw Object.assign(Error('Unsupported optional method'), {code: -32601})
        if (request.method === 'eth_accounts') return state.accounts
        if (request.method === 'eth_chainId') return state.chain
        if (request.method === 'eth_requestAccounts') {
          if (state.reject) { state.reject = false; throw Object.assign(Error('Declined'), { code: 4001 }) }
          return state.accounts = [owner]
        }
        const result = await window.readFixture(request)
        if (result?.fixtureRevert) throw Object.assign(Error('execution reverted'), { code: 3, data: '0x' })
        return result
      },
    }
  }, { owner })
  if (!m.safeLocal && stage === 'draft') {
    const bare = await browser.newPage()
    await bare.goto(url + '/wallet')
    await bare.getByText('Open this page in a browser with an injected Ethereum wallet.').waitFor({ timeout: 7000 })
    assert.ok(await bare.getByRole('button', { name: 'Connect wallet' }).isDisabled())
    await bare.close()
  }
  await page.goto(url + '/wallet')
  const button = name => page.getByRole('button', { name, exact: true })
  /** Wait for a page status instead of relying on timing between parallel reads. */
  async function status(state) {
    step = 'wait for ' + state
    console.log(stage, step)
    try { await page.locator('[data-state="' + state + '"]').waitFor({ timeout: 12000 }) }
    catch { throw Error('Expected ' + state + '; observed ' + await page.getByRole('status').allTextContents()) }
  }
  /** Open the selected deployment in the current wallet session. */
  async function open(expected = 'ready') {
    await button('Open agreement').click(); await status(expected)
  }
  /** Revalidate and download the review exactly as a participant would. */
  async function review(label, kind, role = 'treasury') {
    step = 'prepare ' + label; console.log(stage, step)
    await button(label).click()
    await page.getByTestId('review').waitFor()
    step = 'download ' + kind; console.log(stage, step)
    const [downloaded] = await Promise.all([page.waitForEvent('download', { timeout: 7000 }),
    button('Revalidate and download').click()])
    await downloaded.saveAs(join(folder, kind + '-' + role + '.json'))
    await status('ready')
  }
  /** Drive an EIP-1193 event and wait for the old review to be discarded. */
  async function change(event, value) {
    await page.evaluate(([event, value]) => window.fixtureEvent(event, value), [event, value])
    await page.getByTestId('review').waitFor({ state: 'detached' })
  }
  await status('disconnected')
  await button('Connect wallet').click(); await status('rejected-signature')
  await button('Connect wallet').click(); await status('empty')
  const vault = page.getByLabel('Vault address'), evidence = page.getByLabel('Deployment evidence')
  await evidence.setInputFiles(file); await vault.fill(m.addresses.vault)
  if (stage === 'draft') {
    await vault.fill(m.addresses.escrow); await open('stale-state'); await vault.fill(m.addresses.vault)
    const bad = structuredClone(m); bad.runtime.hook.keccak256 = '0x' + '00'.repeat(32)
    await evidence.setInputFiles({ name: 'other.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(bad)) })
    await open('stale-state')
    const swapped = structuredClone(m)
    swapped.addresses.token0 = m.addresses.token1
    swapped.addresses.token1 = m.addresses.token0
    await evidence.setInputFiles({ name: 'swapped.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(swapped)) })
    await open('stale-state')
    assert.match(await page.getByRole('status').innerText(), /bindings differ/)
    await evidence.setInputFiles(file)
  }
  await open()
  if (stage === 'draft') {
    await review('Accept current terms', 'accept')
    if (m.safeLocal) {
      assert.match(await page.getByTestId('review').innerText(), /Safe digest/)
      assert.match(await page.locator('main').innerText(), /Safe owner/)
      // Consume the reviewed Safe nonce through a genuine threshold transaction outside the page.
      const { data } = JSON.parse(await readFile(join(folder, 'nonce.json')))
      const hash = await client.request({ method: 'eth_sendTransaction', params: [{ from: m.safeLocal.executor, to: m.treasury, data }] })
      assert.equal((await client.waitForTransactionReceipt({ hash })).status, 'success')
      await button('Revalidate and download').click(); await status('stale-state')
      assert.match(await page.getByRole('status').innerText(), /proposed transaction changed/)
      await open(); await review('Accept current terms', 'accept')
    } else {
      const { data } = JSON.parse(await readFile(join(folder, 'revision.json')))
      const hash = await client.request({ method: 'eth_sendTransaction', params: [{ from: owner, to: m.addresses.vault, data }] })
      assert.equal((await client.waitForTransactionReceipt({ hash })).status, 'success')
      await button('Revalidate and download').click(); await status('stale-state')
      const diagnostics = resolve('../.local/verification/wallet-browser')
      await mkdir(diagnostics, { recursive: true })
      await page.screenshot({ path: join(diagnostics, 'rejected-stale-revision.png'), timeout: 5000 })
      await open(); await review('Accept current terms', 'accept')
    }
    await change('chainChanged', '0x1'); await status('wrong-network')
    await change('chainChanged', '0x515'); await status('wrong-network')
    await page.getByLabel('Environment').selectOption('sepolia'); await status('empty')
    await vault.fill(m.addresses.vault); await evidence.setInputFiles(file); await open('stale-state')
    const relabelled = { ...m, network: 'sepolia', chainId: 1301, mode: 'fork-rehearsal' }
    await evidence.setInputFiles({ name: 'wrong-core.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(relabelled)) })
    await open('stale-state')
    assert.match(await page.getByRole('status').innerText(), /Wrong Unichain Sepolia header or PoolManager/)
    await page.getByLabel('Environment').selectOption('local'); await status('wrong-network')
    await change('chainChanged', '0x7a69'); await status('empty')
    await vault.fill(m.addresses.vault); await evidence.setInputFiles(file)
    await change('accountsChanged', ['0x0000000000000000000000000000000000000007']); await open('unauthorized')
    assert.equal(await button('Accept current terms').count(), 0)
    await change('accountsChanged', [m.manager]); await open()
    revertNext = true; await button('Accept current terms').click(); await status('reverted')
    await open(); await review('Accept current terms', 'accept', 'manager')
    await change('disconnect', {}); await status('disconnected')
  } else if (stage === 'accepted') {
    await review('Approve exact A', 'approveA'); await review('Approve exact B', 'approveB')
  } else if (stage === 'blocked') {
    await button('Fund agreement').click()
    await status('reverted')
    assert.equal(await page.getByTestId('review').count(), 0)
  } else if (stage === 'approved') {
    await review('Fund agreement', 'fund')
  } else {
    step = 'check pinned financial reads'
    const state = stage === 'active' ? 'Active' : 'Terminated'
    await page.getByRole('heading', { name: state + ' agreement' }).waitFor()
    const value = label => page.locator('dl div').filter({ has: page.getByText(label, { exact: true }) }).locator('dd').innerText()
    assert.equal(await value('Budget funded'), '100 B')
    assert.equal(await value('Claimed'), '0 B')
    assert.equal(await value('Earned at this block'), await value('Earned and unpaid'))
    if (stage === 'active') {
      assert.equal(await value('Persisted service'), '0 s')
      assert.equal(await value('Projected at this block'), '60 s')
      assert.equal(await value('Earned at this block'), '20 B')
    } else assert.match(await value('Principal recovery'), /Treasury can remove/)
  }
  assert.deepEqual(violations, []); assert.deepEqual(errors, [])
  console.log((m.safeLocal ? 'Safe' : 'EOA'), stage, 'browser check passed')
} catch (error) {
  const directory = resolve('../.local/verification/wallet-browser')
  await mkdir(directory, { recursive: true })
  const shot = join(directory, (m.safeLocal ? 'safe' : 'eoa') + '-' + stage + '-' + Date.now() + '.png')
  await page.screenshot({ path: shot, fullPage: true, timeout: 5000 })
  console.error('Failed browser step', step, 'last RPC', lastRpc, 'status', await page.getByRole('status').allTextContents(),
    'browser errors', errors, 'disallowed calls', violations, 'screenshot', shot)
  throw error
} finally {
  await browser.close()
  await previewServer.close()
  connection.close()
  assert.ok(connection.socket.destroyed, 'fixture IPC is still open')
  console.log(stage, 'closed Chromium, preview and IPC')
}
