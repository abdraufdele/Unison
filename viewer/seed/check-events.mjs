// Exercise the served bundle with a controlled MetaMask provider. Only the two static assets reach loopback.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const origin = 'http://127.0.0.1:8769'
const treasury = '0x8e1ab2E805Ef3CC7941Ee9009a9461e5FB039b25'
const other = '0x0000000000000000000000000000000000000001'
const browser = await chromium.launch({executablePath: process.env.CHROMIUM_PATH})
try {
  const page = await browser.newPage({serviceWorkers:'block'})
  const unexpected = []
  const result = {confirmed:1, paid:'738901587858', status:'ready', nonce:2, purpose:'Deploy principal token A',
    gas:640381, target:other, create:true, cap:2000000, tip:1000000, fee:'1', remaining:'8', projected:'738901587866',
    block:10, digest:'event fixture'}
  let onReview
  await page.route('**/*', async route => {
    const {pathname, origin:host} = new URL(route.request().url())
    if (host === origin && route.request().method() === 'GET' && ['/', '/seed.js'].includes(pathname))
      return route.continue()
    if (host === origin && pathname === '/review' && onReview) {
      await onReview()
      return route.fulfill({json:result})
    }
    unexpected.push(pathname)
    return route.abort()
  })
  await page.addInitScript(({treasury}) => {
    const listeners = new Map()
    const state = {accounts:[treasury], chain:'0x515', methods:[]}
    window.fixture = state
    state.emit = (event, payload) => listeners.get(event)?.(payload)
    const provider = {
      on(event, handler) { listeners.set(event,handler) },
      async request({method}) {
        state.methods.push(method)
        if (method === 'eth_chainId') return state.chain
        if (['eth_accounts', 'eth_requestAccounts'].includes(method)) return state.accounts
        throw Error('Unexpected wallet request '+method)
      }
    }
    window.addEventListener('eip6963:requestProvider', () => window.dispatchEvent(
      new CustomEvent('eip6963:announceProvider',{detail:{provider,info:{rdns:'io.metamask'}}})))
  },{treasury})
  await page.goto(origin)
  await page.click('#connect')
  await page.waitForFunction(()=>document.querySelector('#status').textContent.startsWith('Treasury connected'))

  // Inject notifications during the outstanding review; wait for the final asynchronous result.
  async function exercise(events, expected, enabled) {
    onReview = () => page.evaluate(list => {
      for (const [name, payload] of list) window.fixture.emit(name,payload)
    }, events)
    await page.click('#review')
    await page.waitForFunction(() => /^(Wallet changed during review|Review this transaction|A wallet request is outstanding)/
      .test(document.querySelector('#status').textContent))
    assert.match(await page.locator('#status').innerText(), expected)
    assert.equal(await page.locator('#approve').isEnabled(), enabled)
  }

  await exercise([['accountsChanged',[treasury.toLowerCase(),other]],['chainChanged','0x515']],
    /Review this transaction/,true)
  await exercise([['accountsChanged',[other]],['accountsChanged',[treasury]]], /Wallet changed during review/, false)
  await exercise([['chainChanged','0x1'],['chainChanged','0x515']], /Wallet changed during review/, false)
  await exercise([['accountsChanged',[]]], /Wallet changed during review/, false)
  await exercise([['disconnect',{}]], /Wallet changed during review/, false)
  Object.assign(result, {confirmed:3, nonce:4, status:'pending', purpose:'Deploy hook installer',
    reservedBlock:69443664, transactionHash:null})
  await exercise([['accountsChanged',[treasury]]], /Submission is locked/, false)
  assert.match(await page.locator('#details').innerText(), /Outstanding nonce 4 · reserved at block 69443664/ )
  assert.match(await page.locator('#details').innerText(), /No transaction hash is recorded/)
  await exercise([], /Submission is locked/, false)
  assert.deepEqual(unexpected,[])
  assert.ok((await page.evaluate(()=>window.fixture.methods)).every(method =>
    ['eth_chainId','eth_accounts','eth_requestAccounts'].includes(method)))
  console.log('PASS repeated identity events, transient identity changes, disconnect and pending lock. Zero wallet sends.')
} finally { await browser.close() }
