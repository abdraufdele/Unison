import { useEffect, useMemo, useRef, useState } from 'react'
import { concatHex, encodeFunctionData, formatUnits, hashTypedData, keccak256, type Address, type EIP1193Provider, type Hex } from 'viem'
import { AgreementVault } from './contracts'
import { SafeL2, sepolia } from './walletArtifacts'
import { AgreementFacts } from './wallet'
import { networks, type Network, publicReader, same, walletSnapshot, type Evidence, type WalletSnapshot } from './walletRead'
import { wire } from './walletPrepare'

type Rpc = (r: { method: string; params?: unknown[] }) => Promise<unknown>
type Profile = { proxy?: Address; owners?: Address[]; executor?: Address }
type Fields = { chainId: number; parameters?: { inventory0: string; inventory1: string; budget: string; duration: string; fee: string };
  assets: [Address, Address]; poolManager: Address; vault?: Address; revision?: string; termsHash?: Hex; deadline?: number; kind: string; description: string; safeTxHash?: Hex; typed?: Parameters<typeof hashTypedData>[0];
  owners?: Address[]; sender: Address; treasury: Address; manager: Address; nonce: number; direct?: { data: Hex; to?: Address };
  transaction?: { nonce: string; to: Address; value: string; data: Hex; operation: string; safeTxGas: string; baseGas: string; gasPrice: string; gasToken: Address; refundReceiver: Address }; effects?: Record<string, unknown> }
type Proposal = { id: string; fields: Fields; signatures: Record<Address, Hex> }
type Entry = { kind: string; result: string; outer?: string; hash?: string; block?: number }
type Session = { incomplete?: boolean; pendingHash?: Hex; seedVault: Address; publisher?: Address; chainId: number; canOpenSeed: boolean; context: Hex; instance: string; anchor: { number: number; hash: string }; profile: Profile; actions: string[]; nextActor: string;
  m: Evidence | null; review: Proposal | null; pending: boolean; history: Entry[]; block: number }
type Intent = { ticket: string; tx: { from: Address; to?: Address; data: Hex; chainId: Hex; nonce: Hex; value: Hex } }
class LifecycleIssue extends Error {}
type Signature = { owner: Address; safeTxHash: Hex; signature: Hex }
const labels: Record<string, string> = { accept: 'Accept this revision', revise: 'Revise reference binding', approveA: 'Approve exact A',
  approveB: 'Approve exact B', revokeA: 'Revoke A allowance', revokeB: 'Revoke B allowance', fund: 'Fund principal and compensation',
  activate: 'Activate service', add: 'Add liquidity', remove: 'Remove liquidity', rerange: 'Change range', terminate: 'Terminate service',
  finalizeExpiry: 'Finalize expiry', exitLiquidity: 'Exit liquidity to vault', withdrawIdle: 'Withdraw idle to treasury',
  claim: 'Pay earned compensation', refund: 'Refund unused budget', cancel: 'Cancel agreement', cancelAfterCutoff: 'Cancel after cutoff',
  publishOpening: 'Publish local mock observation' }

/** Limit the adapter to same-origin JSON and show only its bounded validation messages. */
async function requestOperator<T>(command: string, actor: Address, fields: object = {}): Promise<T> {
  const response = await fetch('/api/wallet', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ command, actor, ...fields }), signal: AbortSignal.timeout(command === 'statement' ? 7200000 : 180000) })
  if (response.status === 403) throw new LifecycleIssue('Use the wallet assigned to your session login and the shared site address.')
  if (!response.ok || !response.headers.get('content-type')?.includes('application/json'))
    throw new LifecycleIssue('Start the local wallet operator and open its printed address.')
  const result = await response.json()
  if (result.error) throw new LifecycleIssue(result.error)
  return result.value as T
}

/** Export public artifacts explicitly, preserving full wei and base-unit precision. */
function downloadJson(name: string, value: unknown) {
  const url = URL.createObjectURL(new Blob([wire(value)], { type: 'application/json' }))
  const a = document.createElement('a')
  a.href = url; a.download = name + '.json'; a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/** Translate wallet rejections and avoid displaying provider endpoints or signing diagnostics. */
function declined(error: unknown) {
  return !!error && typeof error === 'object' && 'code' in error && Number(error.code) === 4001
}

/** Re-read wallet identity before each sensitive request, including after asynchronous validation. */
async function verifyWallet(rpc: Rpc, actor: Address, session: Session) {
  const [chain, accounts, anchor] = await Promise.all([rpc({ method: 'eth_chainId' }), rpc({ method: 'eth_accounts' }),
    rpc({ method: 'eth_getBlockByNumber', params: ['0x' + session.anchor.number.toString(16), false] })])
  if (Number(chain) !== session.chainId || !same((accounts as Address[])[0], actor) ||
    (anchor as { hash: string })?.hash !== '0x' + session.anchor.hash) throw new LifecycleIssue('Wallet, chain or deployment anchor changed.')
  if (session.chainId === networks.local) {
    const info = await rpc({ method: 'anvil_metadata' }) as {instanceId: string}
    if (info.instanceId !== session.instance) throw new LifecycleIssue('Local fixture instance changed.')
  } else {
    const pin = await rpc({method: 'eth_getBlockByNumber', params: ['0x' + sepolia.block.toString(16), false]}) as {hash: string}
    const locator = new URLSearchParams(location.search)
    const code = await rpc({method: 'eth_getCode', params: [sepolia.core, 'latest']}) as Hex
    if (!same(locator.get('seed'), session.seedVault) || locator.get('anchor') !== '0x' + session.anchor.hash)
      throw new LifecycleIssue('Open the shared coordinator URL with its verified seed vault and anchor.')
    if (keccak256(code) !== sepolia.coreHash || session.chainId !== networks.sepolia || pin?.hash !== sepolia.blockHash || pin.hash !== session.instance)
      throw new LifecycleIssue('The wallet cannot verify the pinned Unichain Sepolia history.')
  }
}

/** Independently reject a consumed Safe nonce, obsolete revision or expired manager deadline on the wallet's RPC. */
async function verifyReview(provider: EIP1193Provider, session: Session) {
  const fields = session.review?.fields
  if (!fields || fields.chainId !== session.chainId || !same(fields.treasury, session.m?.treasury) ||
      !same(fields.manager, session.m?.manager)) throw new LifecycleIssue('The review belongs to another agreement.')
  const reader = publicReader(provider)
  const block = await reader.getBlock()
  if (fields.vault && fields.termsHash) {
    const hash = await reader.readContract({address: fields.vault, abi: AgreementVault, functionName: 'termsHash', blockNumber: block.number})
    if (hash !== fields.termsHash) throw new LifecycleIssue('Terms changed. Review the new revision.')
  }
  if (fields.transaction) {
    const nonce = await reader.readContract({address: fields.treasury, abi: SafeL2, functionName: 'nonce', blockNumber: block.number})
    if (nonce !== BigInt(fields.transaction.nonce) || !fields.typed || hashTypedData(fields.typed) !== fields.safeTxHash)
      throw new LifecycleIssue('Safe digest or nonce changed. Prepare another proposal.')
  }
  if (fields.deadline && block.timestamp >= BigInt(fields.deadline)) throw new LifecycleIssue('The reviewed execution window expired.')
}

/** Match the requested outer transaction to the reviewed inner call and the two verified detached signatures. */
function verifyEnvelope(intent: Intent, proposal: Proposal) {
  const { tx } = intent, f = proposal.fields
  const inner = f.transaction
  let target = f.direct?.to, data = f.direct?.data
  if (inner) {
    const signed = Object.entries(proposal.signatures).sort(([a], [b]) => a.toLowerCase().localeCompare(b.toLowerCase()))
    if (signed.length !== 2) throw new LifecycleIssue('Two verified signatures are required.')
    target = f.treasury
    data = encodeFunctionData({ abi: SafeL2, functionName: 'execTransaction', args: [inner.to, BigInt(inner.value), inner.data,
      Number(inner.operation), BigInt(inner.safeTxGas), BigInt(inner.baseGas), BigInt(inner.gasPrice), inner.gasToken,
      inner.refundReceiver, concatHex(signed.map(([, s]) => s))] })
  }
  if (Number(tx.chainId) !== f.chainId || !same(tx.from, f.sender) || BigInt(tx.value) !== 0n || Number(tx.nonce) !== f.nonce ||
      tx.to?.toLowerCase() !== target?.toLowerCase() || tx.data !== data) throw new LifecycleIssue('Wallet payload differs from the reviewed transaction.')
}

/** Run one shared local agreement journal across wallet sessions and independent Safe owners. */
export function WalletLifecycle({ provider, account, network }: { network: Network; provider: EIP1193Provider; account: Address }) {
  const client = useMemo(() => publicReader(provider), [provider])
  const rpc = useMemo(() => provider.request.bind(provider) as Rpc, [provider])
  const [session, setSession] = useState<Session>()
  const [snapshot, setSnapshot] = useState<WalletSnapshot>()
  const [vault, setVault] = useState('')
  const [manager, setManager] = useState(''), [useSafe, setUseSafe] = useState(false)
  const [message, setMessage] = useState('Reading agreement journal…'), [busy, setBusy] = useState(false)
  const [imported, setImported] = useState(''), [adapter, setAdapter] = useState('')
  const [limits, setLimits] = useState({ ttl: '30', tickLower: '-1', tickUpper: '1', maxInput0: '900000000', maxInput1: '900000000',
    minOutput0: '0', minOutput1: '0', liquidity: '1000000', lower: '-120', upper: '120' })
  const live = useRef(true), locked = useRef(false)
  const review = session?.review, fields = review?.fields, m = session?.m
  const safeOwner = !!fields?.owners?.some(o => same(o, account))
  /** Bind every action to the exact operator journal last verified by this wallet session. */
  function sessionRequest<T>(command: string, fields: object = {}) {
    if (!session) throw new LifecycleIssue('Refresh the local journal before continuing.')
    return requestOperator<T>(command, account, { ...fields, context: session.context })
  }
  /** Reconcile the canonical journal, then independently authenticate completed product reads with the wallet. */
  async function refresh() {
    const next = await requestOperator<Session>('status', account)
    if (next.chainId !== networks[network]) throw new LifecycleIssue('Start the coordinator for the selected network.')
    await verifyWallet(rpc, account, next)
    if (!live.current) return
    const observed = next.m?.status === 'complete' ? await walletSnapshot(client, next.m) : undefined
    if (live.current) { setSession(next); setSnapshot(observed) }
  }
  /** Serialize UI requests and show a bounded operator diagnostic after stale state or simulation failure. */
  async function perform(action: () => Promise<string | void>) {
    if (locked.current) return
    locked.current = true; setBusy(true)
    try {
      const note = await action()
      await refresh()
      if (live.current) setMessage(note || '')
    } catch (e) {
      if (live.current) {
        setSession(undefined); setSnapshot(undefined)
        try { await refresh() } catch { /* Refresh remains available if identity or the endpoint changed. */ }
        setMessage(declined(e) ? 'Wallet request declined.' : e instanceof LifecycleIssue ?
          e.message : 'The wallet or contract request failed. Refresh to reconcile before retrying.')
      }
    } finally { locked.current = false; if (live.current) setBusy(false) }
  }
  useEffect(() => {
    live.current = true
    void perform(async () => {})
    return () => { live.current = false }
  }, [account, provider])
  useEffect(() => {
    if (!session?.pending) return
    const timer = setInterval(() => { void perform(async () => {}) }, 2500)
    return () => clearInterval(timer)
  }, [session?.pending])
  /** Derive a fresh proposal from the chosen action and user-reviewed execution bounds. */
  async function prepare(kind: string) {
    if (!session) return
    await verifyWallet(rpc, account, session)
    let inputs: Record<string, number | string> = {}
    if (['add', 'remove', 'rerange'].includes(kind)) {
      for (const [name, raw] of Object.entries(limits)) {
        if (kind === 'remove' && ['lower', 'upper'].includes(name)) continue
        if (!/^-?\d+$/.test(raw) || !Number.isSafeInteger(Number(raw))) throw new LifecycleIssue('Enter integral tick, time and base-unit limits.')
        inputs[name] = Number(raw)
      }
    } else if (kind === 'revise') {
      const reference = adapter || m?.addresses.adapter || ''
      inputs = { adapter: reference, source: reference }
    }
    await sessionRequest('review', { kind, inputs })
    return 'Simulation passed. Review the transaction below.'
  }
  /** Confirm the same proposal, onchain Safe digest and connected account directly before signing. */
  async function validate() {
    if (!session || !review) throw new LifecycleIssue('Open a proposal first.')
    const next = await sessionRequest<Session>('validate', { id: review.id })
    await verifyWallet(rpc, account, next)
    if (!live.current || next.review?.id !== review.id) throw new LifecycleIssue('Wallet session or review changed.')
    await verifyReview(provider, next)
    return next
  }
  /** Collect a detached EIP-712 signature without asking the owner to submit a transaction. */
  async function sign() {
    await validate()
    const signature = await rpc({ method: 'eth_signTypedData_v4', params: [account, JSON.stringify(fields!.typed)] })
    await sessionRequest('signature', { id: review!.id, record: { owner: account, safeTxHash: fields!.safeTxHash, signature } })
    return 'Owner signature verified and recorded.'
  }
  /** Persist the nonce and exact envelope before opening the wallet. Unknown responses stay pending. */
  async function submit() {
    if (!session || !review) throw new LifecycleIssue('Open a proposal first.')
    const verified = session
    await verifyWallet(rpc, account, verified)
    const intent = await sessionRequest<Intent>('intent', { id: review!.id })
    let requested = false
    try {
      verifyEnvelope(intent, review)
      await verifyReview(provider, verified)
      await verifyWallet(rpc, account, verified)
      if (!live.current) throw new LifecycleIssue('Wallet session changed before submission.')
      requested = true
      const hash = await rpc({ method: 'eth_sendTransaction', params: [intent.tx] })
      await sessionRequest('submitted', { ticket: intent.ticket, hash })
    } catch (error) {
      if (!requested || declined(error)) await sessionRequest('rejected', { ticket: intent.ticket })
      throw error
    }
    return 'Wallet submitted. See the verified receipt outcome below.'
  }
  /** Download the independently checkable deployment, preview, or statement for this agreement. */
  async function exportRecord(kind: string) {
    downloadJson(kind, await sessionRequest(kind))
  }
  const heading = network === 'local' ? 'Local agreement lifecycle' : 'Unichain Sepolia agreement lifecycle'
  return <section aria-label={heading}>
    <div className="panel"><h2>{heading}</h2>
      <p role="status">{message || (session?.pending ? 'Submission pending. Checking the sender nonce and canonical receipt.' : session?.nextActor)}</p>
      <button disabled={busy} onClick={() => void perform(async () => {})}>Refresh chain and journal</button></div>
    {session && !m && <section className="panel"><h2>Create an agreement</h2>
      <label>Treasury <select aria-label="Treasury" value={useSafe ? 'safe' : 'wallet'} onChange={e => setUseSafe(e.target.value === 'safe')}>
        <option value="wallet">Connected ordinary wallet</option>{session.profile.owners?.some(o => same(o, account)) && <option value="safe">Configured 2-of-3 Safe</option>}</select></label>
      <p>{useSafe ? session.profile.proxy : account}</p><label>Independent manager <input value={manager} onChange={e => setManager(e.target.value)}/></label>
      <button disabled={busy} onClick={() => void perform(async () => { await verifyWallet(rpc, account, session)
        await sessionRequest('start', { treasury: useSafe ? session.profile.proxy : account, manager }) })}>Start creation review</button>
      {session.canOpenSeed && <><h2>Open the configured deployment</h2><label>Existing vault address <input value={vault} onChange={e => setVault(e.target.value)}/></label>
      <button disabled={busy || !vault} onClick={() => void perform(async () => { await verifyWallet(rpc, account, session)
        await sessionRequest('open', { vault }) })}>Open existing agreement</button></>}</section>}
    {session && m && <><section className="panel"><h2>Participants and next action</h2>
      <p>Treasury {m.treasury}</p><p>Manager {m.manager}</p>{m.safeLocal && <><p>Safe owners {m.safeLocal.owners.join(' · ')}</p><p>Executor {session.profile.executor}</p></>}
      <p>{session.nextActor}</p>{session.publisher && <p>Manual observation publisher {session.publisher}. This wallet timestamps a fixed 1 B per A quote. The vault accepts it for 60 chain seconds.</p>}{snapshot && <p>Earned B = funded budget × qualifying seconds ÷ agreed duration, rounded down in base units. Unpaid earnings remain reserved for the manager.</p>}
      {session.actions.includes('revise') && <label>Revision reference adapter <input value={adapter} placeholder={m.addresses.adapter} onChange={e => setAdapter(e.target.value)}/></label>}
      {session.actions.includes('add') && <details open><summary>Manager execution bounds</summary>{Object.entries(limits).map(([name,value]) =>
        <label key={name}>{name}<input value={value} onChange={e => setLimits({ ...limits, [name]: e.target.value })}/></label>)}</details>}
      <div>{session.actions.filter(k => k !== 'publishOpening').map(k => <button key={k} data-action={k} disabled={busy || session.pending}
        onClick={() => void perform(() => prepare(k))}>{labels[k] || k}</button>)}</div></section>
      {session.actions.includes('publishOpening') && <section className="panel"><h2>{network === 'local' ? 'Disposable mock controls' : 'Manual testnet reference'}</h2>
        {network === 'sepolia' && <p>The adapter publisher can timestamp its fixed 1 B per A quote on chain. Activation requires a quote at most 60 seconds old. Refresh and review again if it expires.</p>}
        <button data-action="publishOpening" disabled={busy || session.pending} onClick={() => void perform(() => prepare('publishOpening'))}>{network === 'local' ? labels.publishOpening : 'Refresh manual parity observation'}</button></section>}
      {snapshot && <AgreementFacts s={snapshot} account={account}/>}
      {fields && review && <section className="panel" data-testid="execution-review"><h2>Transaction review</h2>
        <p>{fields.description}</p><p>Chain {fields.chainId} · {fields.safeTxHash ? 'Safe execution' : 'Direct transaction'} · Wallet nonce {fields.nonce}</p>
        <p>Target {fields.transaction?.to || fields.direct?.to || 'New contract'} · Value 0 ETH</p>
        <p>Manager {fields.manager} · Treasury {fields.treasury}</p>
        <p>A {fields.assets[0]} · B {fields.assets[1]} · Pool manager {fields.poolManager}</p>
        {fields.revision && <p>Revision {fields.revision} · Terms hash {fields.termsHash}</p>}
        {fields.parameters && <p>{formatUnits(BigInt(fields.parameters.inventory0), 6)} A and {formatUnits(BigInt(fields.parameters.inventory1), 6)} B principal ·
          {' '}{formatUnits(BigInt(fields.parameters.budget), 6)} B separate budget · {fields.parameters.duration} seconds · Fee {fields.parameters.fee} pips</p>}
        {fields.deadline && <p>Execution deadline {fields.deadline} chain seconds</p>}
        {fields.effects && <details open><summary>Expected contract effects at review</summary><pre>{wire(fields.effects)}</pre></details>}
        <details><summary>Reviewed terms, amounts, limits and calldata</summary><pre>{wire(fields)}</pre></details>
        {fields.safeTxHash && <><p>Executor {fields.sender}</p><p>Safe nonce {fields.transaction?.nonce} · Digest {fields.safeTxHash}</p>
          <p data-testid="signature-count">{Object.keys(review.signatures).length} of 2 signatures verified</p>
          <button disabled={busy} onClick={() => downloadJson('proposal', fields)}>Download proposal</button>
          {safeOwner && !review.signatures[account] && <button disabled={busy || session.pending} onClick={() => void perform(sign)}>Sign Safe proposal</button>}
          {Object.entries(review.signatures).map(([owner, signature]) => <button key={owner}
            onClick={() => downloadJson('signature', { owner, signature, safeTxHash: fields.safeTxHash })}>Export signature {owner}</button>)}
          <label>Detached signature JSON<textarea value={imported} onChange={e => setImported(e.target.value)}/></label>
          <button disabled={busy || !imported || session.pending} onClick={() => void perform(async () => {
            const record: Signature = JSON.parse(imported)
            await sessionRequest('signature', { id: review.id, record }); setImported('')
            return 'Imported owner signature verified.'
          })}>Import signature</button></>}
        {same(fields.sender, account) && <button disabled={busy || session.pending || (!!fields.safeTxHash && Object.keys(review.signatures).length !== 2)}
          onClick={() => void perform(submit)}>Confirm and submit</button>}</section>}
      {m.status === 'complete' && <section className="panel"><h2>Agreement evidence</h2>
        <p>Verify the statement independently against a trusted creation block, vault and archival RPC. The preview models only this managed position.</p>
        {['manifest', 'preview', 'statement'].map(k => <button key={k} disabled={busy || session.pending} onClick={() => void perform(() => exportRecord(k))}>Export {k}</button>)}</section>}
      <section className="panel"><h2>Transaction history</h2>{session.incomplete && <p>Receipt attribution is incomplete. Preserve the journal and check the archive provider. {session.pendingHash && <code>{session.pendingHash}</code>}</p>}{session.pending && <p>Pending wallet request or canonical receipt. Resubmission is locked.</p>}
        {[...session.history].reverse().map((h,i) => <p key={i} data-testid="outcome">{h.kind} · {h.result}{h.hash && <> · Outer receipt {h.outer} in block {h.block} <code>{h.hash}</code></>}</p>)}</section></>}
  </section>
}
