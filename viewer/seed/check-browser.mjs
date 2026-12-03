// This harness forwards wallet requests only to the disposable Anvil UNIX socket supplied by its owner.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
import { ipc } from 'viem/node'
import { createClient, keccak256 } from 'viem'

const [url, socket] = process.argv.slice(2)
assert.match(socket, /^\/tmp\/unison-ops-[^/]+\/node\.ipc$/)
const rpc = createClient({transport:ipc(socket,{retryCount:0})})
const connection = await rpc.transport.getRpcClient()
const treasury = '0x8e1ab2E805Ef3CC7941Ee9009a9461e5FB039b25'
const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH})
let mode = 'account', sends = 0, accepted = 0

// Change only the injected provider view, keeping the verifier on its owned chain.
async function request({method, params}) {
  if (['eth_accounts','eth_requestAccounts'].includes(method))
    return [mode === 'account' ? '0x0000000000000000000000000000000000000001' : treasury]
  if (method === 'eth_chainId' && mode === 'network') return '0x1'
  if (method === 'eth_sendTransaction') {
    sends++
    if (mode === 'reject') return {testError:4001}
    const tx = params[0]
    assert.equal(tx.from,treasury)
    assert.equal(tx.chainId,'0x515')
    assert.equal(Number(tx.nonce),accepted+1)
    if (!accepted) {
      assert.equal(keccak256(tx.data),'0x2d78f344066a522e8262a66f5b48e5097294df8acc4828d65afe03790d9072bb')
      assert.equal(Number(tx.gas),640381)
    }
    const hash = await rpc.request({method,params})
    accepted++
    if (mode === 'lose') return {testError:-32000}
    return hash
  }
  assert.ok(['eth_chainId','eth_getBlockByNumber','eth_getTransactionCount'].includes(method))
  return rpc.request({method,params})
}

try {
  const p = await browser.newPage()
  p.on('pageerror',e=>console.error('Browser error',e.message))
  await p.exposeFunction('ownedRequest',request)
  await p.addInitScript(() => {
    const provider = {on(){},async request(args) {
      const result = await window.ownedRequest(args)
      if (result?.testError) throw Object.assign(new Error('Controlled wallet response'),{code:result.testError})
      return result
    }}
    window.addEventListener('eip6963:requestProvider',()=>window.dispatchEvent(
      new CustomEvent('eip6963:announceProvider',{detail:{provider,info:{rdns:'io.metamask'}}})))
  })
  // Surface the page status on timeout so a failed guard is actionable.
  async function status(pattern) {
    try { await p.waitForFunction(s=>new RegExp(s).test(document.querySelector('#status').textContent),pattern,{timeout:100000}) }
    catch { throw Error('Expected '+pattern+'; page said '+await p.locator('#status').innerText()) }
  }
  await p.goto(url)
  await p.click('#connect'); await status('Select the reviewed treasury'); mode='network'
  await p.click('#connect'); await status('Switch MetaMask'); mode='reject'
  await p.click('#connect'); await status('Treasury connected'); assert.equal(sends,0)
  await p.click('#review'); await status('Review this transaction')
  await p.click('#approve'); await status('Approval rejected'); assert.equal(accepted,0)
  mode='lose'
  await rpc.request({method:'evm_setAutomine',params:[false]})
  await p.click('#review'); await status('Review this transaction')
  await p.click('#approve'); await status('response uncertain')
  await p.reload(); await p.click('#connect'); await status('Treasury connected')
  await p.click('#review'); await status('Submission is locked')
  assert.equal(await p.locator('#approve').isDisabled(),true)
  assert.equal(sends,2)
  await rpc.request({method:'evm_mine',params:[]})
  await rpc.request({method:'evm_setAutomine',params:[true]})
  mode='accept'
  for (let index=1;index<9;index++) {
    await p.click('#review'); await status('Review this transaction')
    assert.match(await p.locator('#details').innerText(),new RegExp('Verified transactions '+index+' / 9'))
    console.log('Confirmed seed nonce',index)
    await p.click('#approve'); await status('Submitted')
  }
  await p.click('#review'); await status('All nine transactions')
  assert.equal(sends,10); assert.equal(accepted,9)
  console.log('PASS wrong account/network, connection without signing, rejection, lost hash, reload pending, nine effects and final manifest')
} finally { await browser.close(); connection.close() }
