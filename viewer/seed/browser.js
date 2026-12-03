import { createWalletClient, custom, formatEther } from 'viem'

const treasury = '0x8e1ab2E805Ef3CC7941Ee9009a9461e5FB039b25'
// Locate controls in the fixed seed page.
const byId = id => document.getElementById(id)
let provider, wallet, review, busy = false, generation = 0
let lastChange = ''
let recoveryRef
const wallets = new Set()
window.addEventListener('eip6963:announceProvider', ({detail}) => {
  if (detail?.info?.rdns === 'io.metamask') wallets.add(detail.provider)
})
window.dispatchEvent(new Event('eip6963:requestProvider'))

// Send only fixed seed commands to the same loopback origin.
async function api(path, body) {
  const reply = await fetch(path, {method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(body)})
  const result = await reply.json()
  if (!reply.ok) throw Error(result.error || 'Seed service rejected the request.')
  return result
}

// The first exposed account is the signer. Extra accounts and address casing do not change that identity.
function hasTreasury(accounts) {
  return Array.isArray(accounts) && typeof accounts[0] === 'string' && accounts[0].toLowerCase() === treasury.toLowerCase()
}

// Compare the provider's hexadecimal chain quantity to chain 1301.
function onSepolia(chainId) {
  return typeof chainId === 'string' && /^0x0*515$/i.test(chainId)
}

// Remember even a transient departure so returning to the treasury cannot revive an in-flight review.
function invalidate(reason) {
  generation++
  lastChange = reason
  review = undefined
  recoveryRef = undefined
  byId('recover').hidden = true
  byId('approve').disabled = true
  byId('details').textContent = ''
  byId('status').textContent = reason + ' Review the account, network and next transaction again.'
}

// Verify the selected account and network directly through the same provider that will receive the request.
async function identity() {
  if (!wallet) throw Error('Connect MetaMask first.')
  const accounts = await wallet.request({method:'eth_accounts'})
  if (!hasTreasury(accounts)) throw Error('Select the reviewed treasury account in MetaMask.')
  if (!onSepolia(await wallet.request({method:'eth_chainId'}))) throw Error('Switch MetaMask to Unichain Sepolia (1301).')
}

// Retain the selected injected provider; connecting alone cannot prompt for a transaction.
async function connect() {
  if (!provider) {
    if (wallets.size > 1) throw Error('Multiple MetaMask providers announced. Use a single MetaMask browser profile.')
    provider = [...wallets][0] || (window.ethereum?.isMetaMask && window.ethereum)
    if (!provider) throw Error('Open this page in the browser profile with MetaMask installed.')
    wallet = createWalletClient({transport: custom(provider, {retryCount:0})})
    provider.on('accountsChanged', accounts => {
      if (!hasTreasury(accounts)) invalidate('MetaMask reported a different or unavailable account.')
    })
    provider.on('chainChanged', chainId => {
      if (!onSepolia(chainId)) invalidate('MetaMask reported a different or unavailable network.')
    })
    provider.on('disconnect', () => invalidate('MetaMask reported a disconnect.'))
  }
  await wallet.request({method:'eth_requestAccounts'})
  await identity()
  byId('status').textContent = 'Treasury connected. Select Review or reconcile.'
}

// Present the current fee observation and the entire remaining budget before opening a wallet prompt.
function display(result) {
  // Format wei losslessly for the wallet review.
  const eth = value => value == null ? 'unavailable' : formatEther(BigInt(value)) + ' test ETH'
  byId('details').textContent = [
    'Treasury ' + treasury, 'Verified transactions ' + result.confirmed + ' / 9',
    'Actual fees paid ' + eth(result.paid),
    ...(result.status === 'pending' ? [result.purpose, 'Outstanding nonce ' + result.nonce +
      ' · reserved at block ' + result.reservedBlock, result.transactionHash
      ? 'Wallet transaction hash ' + result.transactionHash : 'No transaction hash is recorded.'] : []),
    ...(result.status === 'ready' ? [
      result.purpose, (result.create ? 'Predicted deployment ' : 'Target ') + result.target,
      'Nonce ' + result.nonce + ' · value 0 ETH · gas limit ' + result.gas,
      'Max fee ' + result.cap + ' wei/gas · priority ' + result.tip + ' wei/gas',
      'This transaction estimate ' + eth(result.fee), 'Plan SHA-256 ' + result.digest] : []),
    ...(['ready','budgetBlocked'].includes(result.status) ? [
      'Remaining L2 execution at fee cap ' + eth(result.l2),
      'Remaining L1 data ' + eth(result.l1), 'Remaining operator fees ' + eth(result.operator),
      'Remaining estimate ' + eth(result.remaining), 'Paid plus remaining ' + eth(result.projected) + ' / ' + eth(result.limit),
      'Fee observation block ' + result.block + ' · next nonce ' + result.nonce] : [])
  ].join('\n')
  byId('status').textContent = {ready:'Review this transaction before requesting approval.',
    budgetBlocked:result.projected == null ? 'Operator fee unavailable. Review again for a complete quote.'
      : 'Projected fees exceed the cumulative budget. Review again for a fresh quote.',
    pending:'A wallet request is outstanding. Check MetaMask Activity for nonce ' + result.nonce +
      ', then reconcile after inclusion. Submission is locked.',
    complete:'All nine transactions and deployment bindings verified. The mined manifest is saved.'}[result.status]
}

// Reconcile on explicit review. A pending row can never become a second signing request.
async function refresh() {
  review = undefined
  recoveryRef = undefined
  byId('recover').hidden = true
  const epoch = generation
  await identity()
  const result = await api('/review', {})
  await identity()
  if (epoch !== generation) throw Error('Wallet changed during review. ' + lastChange)
  display(result)
  if (result.status === 'ready') review = result
  if (result.status === 'pending' && result.recoveryRef) {
    recoveryRef = result.recoveryRef
    byId('recover').hidden = false
  }
}

// Serialize wallet delivery and recovery across updated seed tabs in this browser profile.
async function withWalletLock(action) {
  if (!navigator.locks) throw Error('Open the loopback page in a browser profile that supports Web Locks.')
  await navigator.locks.request('unison-seed-wallet-1301', {ifAvailable:true}, async lock => {
    if (!lock) throw Error('Another seed tab has an active wallet request. Return to that tab.')
    await action()
  })
}

// Retire only after two read-only checks and the user's nonce-specific acknowledgement.
async function recover() {
  const ref = recoveryRef, epoch = generation
  await identity()
  const observation = await api('/recovery-review', {ref})
  await checkWalletView(observation)
  if (epoch !== generation || ref !== recoveryRef) throw Error('Wallet changed during recovery.')
  const phrase = 'RETIRE ' + observation.nonce
  const answer = window.prompt(
    'Check the original MetaMask profile and close other seed tabs. Confirm that Activity has no transaction for nonce ' +
    observation.nonce + ' and no approval is open.\n\nBoth nonce reads were ' + observation.nonce +
    ' at review block ' + observation.block + '. An earlier request could still arrive. ' +
    'Retirement archives the unknown request. A retry requires a separate review and approval.\n\nType ' + phrase + ' to retire it.')
  if (answer !== phrase) {
    byId('status').textContent = 'Recovery cancelled. The reservation stays locked.'
    return
  }
  await checkWalletView(observation)
  if (epoch !== generation || ref !== recoveryRef) throw Error('Wallet changed during confirmation.')
  const result = await api('/retire', {ref, confirmation:answer})
  if (result.status !== 'retired') throw Error('Recovery outcome uncertain. Review or reconcile.')
  recoveryRef = undefined
  byId('recover').hidden = true
  byId('details').textContent = ''
  byId('status').textContent = 'Archived the unknown request for nonce ' + result.nonce + '. Select Review or reconcile.'
}

// Compare the wallet's own canonical block and pending sender nonce immediately before its prompt.
async function checkWalletView(result) {
  await identity()
  const block = await wallet.request({method:'eth_getBlockByNumber', params:['0x'+result.block.toString(16),false]})
  const nonce = await wallet.request({method:'eth_getTransactionCount', params:[treasury,'pending']})
  if (result.minedNonce !== undefined) {
    const mined = await wallet.request({method:'eth_getTransactionCount', params:[treasury,'latest']})
    if (BigInt(mined) !== BigInt(result.minedNonce)) throw Error('Wallet mined nonce changed. Reconcile before recovery.')
  }
  if (block?.hash !== result.blockHash || BigInt(nonce) !== BigInt(result.nonce))
    throw Error('Wallet RPC disagrees on the observation block or pending nonce. Stop and reconcile.')
}

// Reserve durably before eth_sendTransaction; only an explicit provider rejection releases a reservation.
async function approve() {
  const previous = review, epoch = generation
  review = undefined
  await checkWalletView(previous)
  if (epoch !== generation) throw Error('Wallet changed. Review again.')
  const fresh = await api('/reserve', {account:treasury, chain:'0x515', nonce:previous.nonce})
  display(fresh)
  if (fresh.status !== 'ready') return
  await checkWalletView(fresh)
  if (epoch !== generation) throw Error('Wallet changed. The reserved request remains locked.')
  let hash
  try {
    hash = await wallet.request({method:'eth_sendTransaction', params:[fresh.tx]}, {retryCount:0})
  } catch (error) {
    if (error.code === 4001 || error.cause?.code === 4001) {
      await api('/report',{id:fresh.id, outcome:'rejected'})
      throw Error('Approval rejected. Stopped. Review again to start a new attempt.')
    }
    throw Error('Wallet response uncertain. Select Review or reconcile. Do not submit again.')
  }
  await api('/report',{id:fresh.id, outcome:hash})
  byId('status').textContent = 'Submitted '+hash+'. Select Review or reconcile to verify inclusion.'
}

// Serialize clicks in this tab; the server also serializes reservations across tabs and restarts.
function bindButton(id, action) {
  byId(id).onclick = async () => {
    if (busy) return
    busy = true
    byId('approve').disabled = true
    byId('status').textContent = 'Checking…'
    try { await action() }
    catch (error) { review = undefined; byId('details').textContent = ''; byId('status').textContent = error.shortMessage || error.message }
    finally { busy = false; byId('approve').disabled = !review }
  }
}

bindButton('connect', connect)
bindButton('review', refresh)
bindButton('approve', () => withWalletLock(approve))
bindButton('recover', () => withWalletLock(recover))
