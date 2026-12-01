// Controlled injected wallets on a private Anvil. Only explicit page requests sign or send lifecycle transactions.
import assert from 'node:assert/strict'
import { mkdir, readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { chromium } from 'playwright-core'
import { createPublicClient, encodeFunctionData, parseAbi } from 'viem'
import { ipc } from 'viem/node'

const [dir, socket, origin] = process.argv.slice(2)
const seed = JSON.parse(await readFile(join(dir, 'seed.json')))
const client = createPublicClient({ transport: ipc(socket, { retryCount: 0 }), cacheTime: 0 })
const connection = await client.transport.getRpcClient()
const rpc = (method, params = []) => client.request({ method, params })
const accounts = await rpc('eth_accounts')
const safe = seed.safeLocal, manager = seed.manager, owner = safe?.owners[0] || seed.treasury
const executor = safe?.executor || owner
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH, headless: true })
const page = await browser.newPage()
page.setDefaultTimeout(16000)
const errors = []
page.on('pageerror', e => errors.push(e.name))
const allowed = new Set(['eth_getBlockByNumber', 'eth_getCode', 'eth_getTransactionReceipt', 'eth_getTransactionByHash',
  'eth_call', 'eth_getStorageAt', 'anvil_metadata', 'eth_chainId', 'eth_getTransactionCount'])
let selected = owner, interrupt = '', step = 'connect'
const btn = name => page.getByRole('button', { name, exact: true })
const status = page.getByRole('status')
const outcomes = page.getByTestId('outcome')
const journal = async () => JSON.parse(await readFile(join(dir, 'journal.json')))
const ready = () => page.waitForFunction(() => [...document.querySelectorAll('button')].some(b => b.textContent === 'Refresh chain and journal' && !b.disabled))
/** Switch the selected participant using the same EIP-1193 signal as an extension. */
async function switchTo(address) {
  if (selected === address) {
    await clickReady(btn('Refresh chain and journal'))
    return
  }
  selected = address
  await page.evaluate(a => window.selectActor(a), address)
  await page.getByRole('heading', { name: 'Local agreement lifecycle' }).waitFor()
  await ready()
}
/** Wait until both a bounded request and the resulting authoritative state read have finished. */
async function clickReady(locator) {
  await locator.click()
  await ready()
}
/** Assemble a new product-specific proposal from the page's current role and state. */
async function review(kind, actor) {
  step = kind
  console.log(safe ? 'Safe' : 'EOA', kind)
  await switchTo(actor)
  await clickReady(page.locator('[data-action="' + kind + '"]'))
  assert.equal(await page.getByTestId('execution-review').count(), 1, await status.allTextContents())
  assert.equal((await journal()).review.fields.kind, kind)
}
/** Gather independently issued signatures, including importing a detached record from a second owner. */
async function signPair() {
  await clickReady(btn('Sign Safe proposal'))
  assert.match(await page.getByTestId('signature-count').textContent(), /1 of 2/)
  await switchTo(executor)
  assert.ok(await btn('Confirm and submit').isDisabled(), 'one signature must never enable execution')
  const p = (await journal()).review.fields
  if (step === 'create vault') {
    const [first, signature] = Object.entries((await journal()).review.signatures)[0]
    await page.getByLabel('Detached signature JSON').fill(JSON.stringify({owner:first, signature, safeTxHash:'0x' + '00'.repeat(32)}))
    await clickReady(btn('Import signature'))
    assert.match(await status.textContent(), /another proposal/)
    assert.ok(await btn('Confirm and submit').isDisabled())
  }
  const signer = safe.owners[1]
  // Independent owner wallet signs the exported typed data outside the executor page.
  const signature = await rpc('eth_signTypedData_v4', [signer, p.typed])
  await page.getByLabel('Detached signature JSON').fill(JSON.stringify({ owner: signer, safeTxHash: p.safeTxHash, signature }))
  await clickReady(btn('Import signature'))
  assert.match(await page.getByTestId('signature-count').textContent(), /2 of 2/)
}
/** Submit explicitly, then require an attributed product outcome and canonical outer receipt. */
async function complete(kind, actor, expected = 'confirmed') {
  await review(kind, actor)
  if ((await journal()).review.fields.safeTxHash) await signPair()
  const count = await outcomes.count()
  await clickReady(btn('Confirm and submit'))
  if (interrupt === 'mining-paused') {
    const pending = (await journal()).pending
    assert.ok(pending && !pending.hash, 'the interrupted wallet response must leave no hash')
    await page.evaluate(() => window.switchNetwork('0x1'))
    await page.locator('[data-state="wrong-network"]').waitFor()
    assert.equal(await btn('Confirm and submit').count(), 0)
    await page.evaluate(() => window.switchNetwork('0x7a69'))
    await page.getByText('Pending wallet request or canonical receipt. Resubmission is locked.').waitFor()
    await page.reload()
    await page.getByText('Pending wallet request or canonical receipt. Resubmission is locked.').waitFor()
    assert.ok(await btn('Confirm and submit').isDisabled())
    const duplicate = await page.evaluate(async actor => {
      const post = async fields => (await (await fetch('/api/wallet', {method:'POST',
        headers:{'Content-Type':'application/json'}, body:JSON.stringify({actor,...fields})})).json())
      const {value} = await post({command:'status'})
      return post({command:'intent', context:value.context, id:value.review.id})
    }, selected)
    assert.match(duplicate.error, /pending/)
    console.log('Lost response, network switch, reload and duplicate intent lock verified')
    await rpc('evm_setAutomine', [true]); await rpc('evm_mine')
    interrupt = ''
    await clickReady(btn('Refresh chain and journal'))
  }
  assert.equal(await outcomes.count(), count + 1, await status.allTextContents())
  assert.match(await outcomes.first().textContent(), new RegExp(kind + ' · ' + expected))
}
/** Wait for a separate canonical fixture receipt so sibling effects cannot be misattributed to a browser action. */
async function mineControl(tx) {
  const hash = await rpc('eth_sendTransaction', [tx])
  const receipt = await client.waitForTransactionReceipt({hash, pollingInterval:50, timeout:8000})
  assert.equal(receipt.status, 'success')
}
/** Change only fixture token transfer behavior, independently of any browser action route. */
async function setFault(from, to, value) {
  const data = encodeFunctionData({ abi: parseAbi(['function setFault(address,address,uint8)']), functionName: 'setFault', args: [from,to,value] })
  await mineControl({ from: accounts[8], to: seed.addresses.token1, data })
}
/** Mine an exact future timestamp on this owned chain for the tested cooldown or expiry boundary. */
async function advance(seconds) {
  await rpc('evm_setNextBlockTimestamp', [Number((await client.getBlock()).timestamp) + seconds])
  await rpc('evm_mine')
}
try {
  await page.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort())
  await page.exposeFunction('walletRpc', async ({method, params}) => {
    if (method === 'eth_accounts' || method === 'eth_requestAccounts') return [selected]
    if (method === 'eth_sendTransaction' || method === 'eth_signTypedData_v4') {
      const actor = method === 'eth_sendTransaction' ? params[0].from : params[0]
      assert.equal(actor.toLowerCase(), selected.toLowerCase())
      if (interrupt === 'reject') { interrupt = ''; return { declined: true } }
      if (method === 'eth_signTypedData_v4') return rpc(method, [actor, JSON.parse(params[1])])
      if (interrupt === 'pause') {
        await rpc('evm_setAutomine', [false])
        await rpc(method, params)
        interrupt = 'mining-paused'
        return { lostResponse: true }
      }
      if (interrupt === 'replace') { interrupt = ''; return rpc(method, [{ from: actor, nonce: params[0].nonce, to: actor, value: '0x0' }]) }
      if (interrupt === 'payment') { interrupt = ''; await setFault((await journal()).m.addresses.escrow, manager, 1) }
      if (interrupt === 'fault') { interrupt = ''; await setFault(seed.treasury, (await journal()).m.addresses.escrow, 1) }
    } else assert.ok(allowed.has(method), method)
    return rpc(method, params)
  })
  await page.addInitScript(() => {
    const events = new Map()
    let chain = '0x7a69'
    window.switchNetwork = value => { chain = value; for (const cb of events.get('chainChanged') || []) cb(value) }
    window.selectActor = a => { for (const cb of events.get('accountsChanged') || []) cb([a]) }
    window.ethereum = {
      on(event, cb) { if (!events.has(event)) events.set(event, new Set()); events.get(event).add(cb) },
      removeListener(event, cb) { events.get(event)?.delete(cb) },
      async request(r) {
        if (r.method === 'eth_chainId') return chain
        const result = await window.walletRpc(r)
        if (result?.lostResponse) throw Error('Fixture disconnected after submitting.')
        if (result?.declined) throw Object.assign(Error('unison-lifecycle-private-rpc-canary'), { code: 4001 })
        return result
      },
    }
  })
  await page.goto(origin + '/wallet?lifecycle')
  await page.getByLabel('Independent manager').fill(manager)
  if (safe) await page.getByRole('region', {name:'Local agreement lifecycle'}).getByRole('combobox').selectOption('safe')
  await clickReady(btn('Start creation review'))
  await review('create vault', owner)
  interrupt = 'reject'
  await clickReady(btn(safe ? 'Sign Safe proposal' : 'Confirm and submit'))
  assert.match(await status.textContent(), /declined/)
  assert.ok(!(await page.locator('body').innerText()).includes('unison-lifecycle-private-rpc-canary'))
  interrupt = 'pause'
  await complete('create vault', owner)
  for (const kind of ['create escrow','install hook','bind actual custody','initialize mock pair'])
    await complete(kind, kind === 'bind actual custody' ? owner : executor)
  let m = (await journal()).m
  assert.equal(m.treasury, seed.treasury)
  assert.notEqual(m.addresses.vault, seed.addresses.vault)
  assert.equal(m.status, 'complete')
  if (!safe) {
    await complete('accept', manager)
    await review('accept', owner)
    const abi = parseAbi(['function revise((address poolManager,address token0,address token1,address hook,address escrow,address referenceAdapter,address referenceSource))'])
    const b = m.addresses
    const data = encodeFunctionData({ abi, functionName: 'revise', args: [{poolManager:b.core,token0:b.token0,token1:b.token1,hook:b.hook,escrow:b.escrow,referenceAdapter:b.adapter,referenceSource:b.adapter}] })
    await mineControl({ from:owner,to:b.vault,data })
    const count = await outcomes.count()
    await clickReady(btn('Confirm and submit'))
    assert.match(await status.textContent(), /Stale|changed|revision/)
    assert.equal(await outcomes.count(),count)
    await complete('revise', owner)
  }
  await complete('accept', owner)
  await complete('accept', manager)
  if (safe) {
    await review('approveA', owner)
    await mineControl({from:executor,to:safe.proxy,data:JSON.parse(await readFile(join(dir,'nonce.json')))})
    await clickReady(btn('Sign Safe proposal'))
    assert.match(await status.textContent(), /Stale/)
  } else {
    interrupt = 'replace'
    await complete('approveA', owner, 'replaced')
  }
  await complete('approveA',owner); await complete('approveB',owner)
  interrupt = 'fault'
  await complete('fund',owner,safe ? 'inner-failure' : 'outer-revert')
  assert.match(await outcomes.first().textContent(), safe ? /Outer receipt mined/ : /Outer receipt reverted/)
  await setFault(m.treasury,m.addresses.escrow,0)
  await complete('fund',owner)
  await complete('publishOpening',executor)
  await complete('activate',owner)
  await advance(32)
  await complete('add',manager)
  // Leave a nonqualifying interval in the expiry path so both a claim and a refund are funded.
  if (safe) {
    await advance(31)
    await switchTo(manager)
    await page.getByLabel('liquidity', {exact:true}).fill('2000000')
    await complete('remove',manager)
    await advance(301)
    await complete('finalizeExpiry',executor)
  } else {
    await advance(31)
    await switchTo(manager)
    for (const [field,value] of [['lower','-180'],['upper','180'],['liquidity','100000000000']])
      await page.getByLabel(field, {exact:true}).fill(value)
    await complete('rerange',manager)
    await complete('terminate',owner)
  }
  interrupt = 'payment'
  await complete('claim',manager,'outer-revert')
  await switchTo(manager)
  await clickReady(page.locator('[data-action="claim"]'))
  assert.match(await status.textContent(), /failed|revert/i)
  await complete('exitLiquidity',owner)
  await complete('withdrawIdle',owner)
  await complete('refund',executor)
  const reserved = await client.readContract({address:m.addresses.escrow, abi:parseAbi(['function reserved() view returns(uint256)']),functionName:'reserved'})
  assert.ok(reserved > 0n)
  await setFault(m.addresses.escrow,manager,0)
  await complete('claim',manager)
  for (const kind of ['manifest','preview','statement']) {
    const [file] = await Promise.all([page.waitForEvent('download'), clickReady(btn('Export ' + kind))])
    await file.saveAs(join(dir, kind + '.json'))
    const value = JSON.parse(await readFile(join(dir, kind + '.json')))
    assert.ok(JSON.stringify(value).includes(m.addresses.vault))
    assert.ok(value.schema)
  }
  console.log('Mined failed manager claim, principal recovery, reserved earnings and restored claim verified')
  assert.deepEqual(errors, [])
  console.log(safe ? 'Safe' : 'EOA', 'browser journey passed')
} catch (error) {
  const path = '../.local/verification/wallet-lifecycle-' + (safe ? 'safe' : 'eoa') + '.png'
  await mkdir('../.local/verification', { recursive:true })
  await page.screenshot({path,timeout:5000}).catch(() => {})
  console.error(step, (await status.allTextContents()).join(' ').slice(0,200))
  throw error
} finally {
  await browser.close(); connection.close()
}
