// Exercise RainbowKit discovery with two isolated EIP-6963 transports and no signing-capable RPC.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
import { preview } from 'vite'
const server = await preview({ preview: {host:'127.0.0.1', port:0}, logLevel:'error' })
const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH, headless:true})
try {
  const page = await browser.newPage({viewport:{width:390,height:844}})
  const requests = []
  page.on('pageerror', error => console.error('Picker error', error.message.slice(0,180)))
  await page.exposeFunction('recordCall', (name, method) => requests.push([name, method]))
  await page.addInitScript(() => {
    for (const [i,name] of ['Treasury extension','Manager extension'].entries()) {
      const listeners = new Map()
      const address = '0x' + String(i + 1).repeat(40)
      const provider = {
        on(event, fn) { if (!listeners.has(event)) listeners.set(event,new Set()); listeners.get(event).add(fn) },
        removeListener(event, fn) { listeners.get(event)?.delete(fn) },
        async request({method}) {
          await window.recordCall(name, method)
          if (method === 'eth_chainId') return '0x7a69'
          if (method === 'eth_requestAccounts' || method === 'eth_accounts') return [address]
          throw Object.assign(Error('Unsupported'), {code:-32601})
        },
      }
      const detail = {provider,info:{name,uuid:crypto.randomUUID(),rdns:'test.unison.wallet' + i,
        icon:'data:image/svg+xml,<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"><circle r="14"/></svg>'}}
      window.addEventListener('eip6963:requestProvider', () => window.dispatchEvent(new CustomEvent('eip6963:announceProvider',{detail})))
    }
  })
  await page.goto('http://127.0.0.1:' + server.httpServer.address().port + '/wallet')
  const connect = page.getByRole('button',{name:'Connect wallet',exact:true})
  await page.waitForFunction(() => [...document.querySelectorAll('button')].some(b => b.textContent === 'Connect wallet' && !b.disabled))
  await connect.focus()
  await page.keyboard.press('Enter')
  await page.getByText('Manager extension',{exact:true}).waitFor({timeout:8000}).catch(async error => {
    console.error('Picker contents:', (await page.locator('body').innerText()).slice(-800))
    throw error
  })
  assert.equal(await page.getByText('WalletConnect',{exact:true}).count(), 0)
  await page.keyboard.press('Escape')
  await connect.click()
  await page.getByText('Manager extension',{exact:true}).click()
  await page.getByText('0x' + '2'.repeat(40),{exact:true}).waitFor()
  await page.reload()
  await page.getByText('0x' + '2'.repeat(40),{exact:true}).waitFor()
  await page.getByRole('button',{name:'Disconnect wallet'}).click()
  await connect.waitFor()
  assert.ok(requests.some(([name, method]) => name === 'Manager extension' && method === 'eth_requestAccounts'))
  assert.ok(requests.every(([name, method]) => ['eth_accounts','eth_chainId','wallet_revokePermissions'].includes(method) ||
    name === 'Manager extension' && ['wallet_requestPermissions','eth_requestAccounts'].includes(method)), JSON.stringify(requests))
  console.log('Two installed providers, keyboard picker, selected account, reconnect and disconnect passed without signing.')
} finally {
  await browser.close()
  await server.close()
}
