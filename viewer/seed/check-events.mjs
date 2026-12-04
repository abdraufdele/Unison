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
  let blockedQuote
  let recoveryPosts = 0
  let onReview
  await page.route('**/*', async route => {
    const {pathname, origin:host} = new URL(route.request().url())
    if (host === origin && route.request().method() === 'GET' && ['/', '/seed.js'].includes(pathname))
      return route.continue()
    if (host === origin && pathname === '/review' && onReview) {
      await onReview()
      return route.fulfill({json:result})
    }
    if (host === origin && pathname === '/reserve' && blockedQuote)
      return route.fulfill({json:blockedQuote})
    if (host === origin && pathname === '/recovery-review') {
      assert.deepEqual(route.request().postDataJSON(),{ref:'test-review'})
      return route.fulfill({json:{nonce:4, minedNonce:4, block:10, blockHash:'test-block'}})
    }
    if (host === origin && pathname === '/retire') {
      assert.deepEqual(route.request().postDataJSON(),{ref:'test-review', confirmation:'RETIRE 4'})
      recoveryPosts++
      return route.fulfill({json:{status:'retired', nonce:4}})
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
        if (method === 'eth_getBlockByNumber') return {hash:'test-block'}
        if (method === 'eth_getTransactionCount') return '0x4'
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
  // Replace a previously affordable review with the actual blocked reservation quote.
  Object.assign(result,{nonce:4,blockHash:'test-block',limit:'1000000000000000',l2:'4',l1:'4',operator:'0'})
  for (const projected of ['1000000000000001',null]) {
    await exercise([],/Review this transaction/,true)
    blockedQuote = {...result, status:'budgetBlocked', block:11, projected,
      operator:projected === null ? null : '0', remaining:projected === null ? null : '999261098412143'}
    await page.click('#approve')
    await page.waitForFunction(()=>/^(Projected fees exceed|Operator fee unavailable)/.test(document.querySelector('#status').textContent))
    const details = await page.locator('#details').innerText()
    assert.match(details,/Fee observation block 11/)
    assert.match(details,projected === null ? /Paid plus remaining unavailable/ : /Paid plus remaining 0.001000000000000001/)
    assert.equal(await page.locator('#approve').isEnabled(),false)
  }
  blockedQuote = undefined
  Object.assign(result, {confirmed:3, nonce:4, status:'pending', purpose:'Deploy hook installer',
    reservedBlock:69443664, transactionHash:null, recoveryRef:"test-review"})
  await exercise([['accountsChanged',[treasury]]], /Submission is locked/, false)
  assert.match(await page.locator('#details').innerText(), /Outstanding nonce 4 · reserved at block 69443664/ )
  assert.match(await page.locator('#details').innerText(), /No transaction hash is recorded/)
  await exercise([], /Submission is locked/, false)
  // Keep every recovery operation intercepted, including the positive acknowledgement.
  for (const answer of [null,'RETIRE 3','RETIRE 4']) {
    page.once('dialog', dialog => answer === null ? dialog.dismiss() : dialog.accept(answer))
    await page.click('#recover')
    await page.waitForFunction(() => /^(Recovery cancelled|Archived the unknown request)/.test(document.querySelector('#status').textContent))
    assert.equal(recoveryPosts,answer === 'RETIRE 4' ? 1 : 0)
    assert.equal(await page.locator('#approve').isEnabled(),false)
  }
  assert.deepEqual(unexpected,[])
  assert.ok((await page.evaluate(()=>window.fixture.methods)).every(method =>
    ['eth_chainId','eth_accounts','eth_requestAccounts','eth_getBlockByNumber','eth_getTransactionCount'].includes(method)))
  console.log('PASS repeated identity events, transient identity changes, disconnect and explicit retirement after cancellation. Zero wallet sends.')
} finally { await browser.close() }
