import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { formatUnits, getAddress, isAddress, type Address, type EIP1193Provider } from 'viem'
import {
  networks, parseEvidence, publicReader, same, walletSnapshot, WalletIssue,
  type Network, type Status, type WalletSnapshot
} from './walletRead'
import { actionNames, available, prepareReview, walletRole, wire, type Action } from './walletPrepare'

import { WalletLifecycle } from './walletLifecycle'

type Injected = EIP1193Provider
type Notice = { state: Status; text: string }
const titles: Record<Status, string> = {
  empty: 'Open an agreement', loading: 'Checking contracts', ready: 'Verified observation',
  'wrong-network': 'Wrong network', unauthorized: 'Observer access', 'stale-state': 'Refresh required',
  'rejected-signature': 'Request declined', reverted: 'Simulation reverted', pending: 'Waiting for review', disconnected: 'Wallet disconnected'
}
const phases = ['Draft', 'Accepted', 'Funded', 'Cancelled', 'Active', 'Terminated', 'Expired']
const reasons = ['Awaiting activation', 'Clock stopped', 'Period ended', 'No matching position', 'Below minimum liquidity',
  'Opening band uncovered', 'Range outside permitted bounds', 'Tick outside the position']

/** Present a stable, accessible status without relaying provider URLs or raw error messages. */
function WalletNotice({ notice }: { notice: Notice }) {
  return <div className="wallet-notice" role="status" data-state={notice.state}>
    <strong>{titles[notice.state]}</strong><span>{notice.text}</span></div>
}

/** Render related fields as labelled values, including full addresses that wrap on small screens. */
function Facts({ items }: { items: [string, ReactNode][] }) {
  return <dl>{items.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
}

/** Map wallet rejection and contract failures to actionable text without echoing transport internals. */
function problem(error: unknown): Notice {
  if (error instanceof WalletIssue) return { state: error.state, text: error.message }
  if (typeof error === 'object' && error && 'code' in error && error.code === 4001)
    return { state: 'rejected-signature', text: 'The wallet declined the request. You can try again.' }
  return { state: 'stale-state', text: 'The selected evidence or wallet RPC could not be verified. Check the file, vault and network.' }
}

/** Listen for the wallet changing identity and invalidate in-flight requests from its previous session. */
function useWallet(provider?: Injected) {
  const [account, setAccount] = useState<Address>()
  const [chain, setChain] = useState<number>()
  const [epoch, setEpoch] = useState(0)
  const [notice, setNotice] = useState<Notice>()
  const serial = useRef(0)
  /** Read authorized accounts silently or make one explicit wallet connection request. */
  async function sync(prompt = false) {
    if (!provider) return
    const id = ++serial.current
    setEpoch(id); setAccount(undefined); setChain(undefined)
    setNotice({ state: prompt ? 'pending' : 'loading', text: prompt ? 'Confirm connection in your wallet.' : 'Reading the wallet network.' })
    try {
      const accounts = await provider.request({ method: prompt ? 'eth_requestAccounts' : 'eth_accounts' })
      const network = await provider.request({ method: 'eth_chainId' })
      if (id !== serial.current) return
      setAccount(accounts[0] && isAddress(accounts[0]) ? getAddress(accounts[0]) : undefined)
      setChain(Number(network)); setNotice(undefined)
    } catch (error) { if (id === serial.current) setNotice(problem(error)) }
  }
  useEffect(() => {
    if (!provider) return
    const change = () => { void sync() }
    const disconnect = () => {
      setEpoch(++serial.current); setAccount(undefined); setChain(undefined)
      setNotice({ state: 'disconnected', text: 'Reconnect the wallet to read the selected network.' })
    }
    provider.on('accountsChanged', change); provider.on('chainChanged', change); provider.on('disconnect', disconnect)
    void sync()
    return () => {
      ++serial.current; provider.removeListener('accountsChanged', change)
      provider.removeListener('chainChanged', change); provider.removeListener('disconnect', disconnect)
    }
  }, [provider])
  return { account, chain, epoch, notice, connect: () => sync(true) }
}

/** Show the contract’s terms and financial rights at exactly one identified observation. */
export function AgreementFacts({ s, account }: { s: WalletSnapshot; account?: Address }) {
  const p = s.terms.parameters
  const units = (n: bigint) => formatUnits(n, 6)
  const terminal = [3, 5, 6].includes(s.phase)
  const failures = reasons.filter((_, i) => (s.qualification[1] & (1 << i)) !== 0)
  return <>
    <div className="wallet-heading"><div className="context">Revision {String(s.terms.revision)} · {s.m.network}{s.m.mode === 'fork-rehearsal' ? ' (owned fork)' : ''}</div>
      <h2>{phases[s.phase]} agreement</h2><p>Block {String(s.block.number)} · Chain time {String(s.block.timestamp)} s</p><code>{s.block.hash}</code></div>
    <div className="twocol">
      <section className="panel"><h2>Service and compensation</h2><Facts items={[
        ['Qualification', s.qualification[0] ? 'Qualifying' : failures.join(' · ') || 'Unqualified'],
        ['Persisted service', s.persisted + ' s'], ['Projected at this block', s.projected + ' s'],
        ['Budget funded', units(s.funded) + ' B'], ['Earned at this block', units(s.earned) + ' B'],
        ['Claimed', units(s.claimed) + ' B'], ['Earned and unpaid', units(s.unpaid) + ' B'],
        ['Refundable', units(s.refundable) + ' B'], ['Refunded', units(s.refunded) + ' B'],
      ]} /></section>
      <section className="panel"><h2>Consent and recovery</h2><Facts items={[
        ['Wallet role', walletRole(s, account)], ['Treasury consent', s.consentT === s.terms.revision ? 'Accepted' : 'Awaiting consent'],
        ['Manager consent', s.consentM === s.terms.revision ? 'Accepted' : 'Awaiting consent'],
        ['Funded principal', units(s.principal0) + ' A · ' + units(s.principal1) + ' B'],
        ['Vault idle', units(s.balances[0].vault) + ' A · ' + units(s.balances[1].vault) + ' B'],
        ['Principal recovery', terminal ? (s.liquidity ? 'Treasury can remove liquidity and withdraw idle assets.' :
          s.balances.some(b => b.vault > 0n) ? 'Treasury can withdraw idle assets.' : 'No remaining vault principal.') :
          s.phase === 4 ? 'Treasury can terminate, then recover principal.' : 'Treasury can cancel before activation.'],
      ]} /></section>
    </div>
    <details className="panel" open><summary>Agreement terms and participants</summary><Facts items={[
      ['Connected wallet', account || 'Disconnected'], ['Treasury', s.terms.treasury], ['Manager', s.terms.manager],
      ...(s.safe ? [['Safe owners', s.safe.owners.join(' · ')], ['Safe threshold', s.safe.threshold + ' of ' + s.safe.owners.length]] as [string, string][] : []),
      ['Vault', s.a.vault], ['Terms hash', s.hash], ['Token A', s.a.token0], ['Token B', s.a.token1], ['Fee', String(p.fee) + ' pips'],
      ['Agreed principal', units(p.inventory0) + ' A · ' + units(p.inventory1) + ' B'], ['Separate compensation budget', units(p.budget) + ' B'],
      ['Service duration', p.duration + ' s'], ['Activation cutoff', String(s.terms.activationCutoff)],
      ['Start / scheduled end', s.start ? s.start + ' / ' + s.end : 'Awaiting activation'],
      ['Minimum / maximum liquidity', p.minLiquidity + ' / ' + p.maxLiquidity], ['Escrow', s.a.escrow],
    ]} /><details><summary>Full terms for this revision</summary><pre>{wire(s.terms)}</pre></details></details>
  </>
}

type Locator = { vault: string; file?: File }

/** Keep the locator in memory across account changes while discarding every verified read and review. */
function Workspace({ provider, account, network, locator, onLocator }: {
  provider: Injected; account?: Address; network: Network;
  locator: Locator; onLocator: (value: Locator) => void
}) {
  const client = useMemo(() => publicReader(provider), [provider])
  const { vault, file } = locator
  const [s, setSnapshot] = useState<WalletSnapshot>(), [review, setReview] = useState<Awaited<ReturnType<typeof prepareReview>>>()
  const [notice, setNotice] = useState<Notice>({ state: 'empty', text: 'Enter a vault address and choose its completed unison.deployment.v1 JSON file.' })
  const generation = useRef(0)
  const busy = notice.state === 'pending' || notice.state === 'loading'
  useEffect(() => () => { ++generation.current }, [])
  /** Clear any state derived from a locator before an edited field can be used again. */
  function invalidate() {
    ++generation.current; setReview(undefined); setSnapshot(undefined)
    setNotice({ state: 'empty', text: 'Open the selected vault to verify its contracts.' })
  }
  /** Re-read first, compare the review commitment, then export an unsigned package only for this wallet session. */
  async function inspect(kind?: Action, download = false) {
    const id = ++generation.current
    setNotice({ state: kind ? 'pending' : 'loading', text: kind ? 'Rechecking the wallet, terms and simulation.' : 'Validating creation, runtime code and balances.' })
    try {
      if (!file || file.size > 4 * 1024 * 1024) throw new WalletIssue('stale-state', 'Choose a deployment JSON file up to 4 MiB.')
      const m = parseEvidence(await file.text(), network, vault.trim())
      const next = await walletSnapshot(client, m)
      if (id !== generation.current) return
      let prepared
      if (kind && s && account) {
        if (next.hash !== s.hash) throw new WalletIssue('stale-state', 'Terms changed since the displayed revision. Open the agreement again.')
        prepared = await prepareReview(client, next, account, kind)
        if (download && review?.commitment !== prepared.commitment)
          throw new WalletIssue('stale-state', 'The proposed transaction changed. Prepare a fresh review.')
      }
      const [accounts, chain] = await Promise.all([provider.request({ method: 'eth_accounts' }), client.getChainId()])
      if (id !== generation.current) return
      if ((account || accounts[0]) && !same(account, accounts[0]) || chain !== m.chainId)
        throw new WalletIssue('stale-state', 'Wallet identity changed during review.')
      if (prepared && download) {
        const url = URL.createObjectURL(new Blob([wire(prepared.envelope) + '\n'], { type: 'application/json' }))
        const link = document.createElement('a'); link.href = url; link.download = 'unison-' + kind + '-unsigned.json'; link.click()
        setTimeout(() => URL.revokeObjectURL(url), 1000)
      }
      setReview(prepared); setSnapshot(next)
      setNotice(walletRole(next, account) === 'Observer' ? { state: 'unauthorized', text: 'You can inspect this agreement. Connect a named participant to prepare an action.' } :
        { state: 'ready', text: prepared ? (download ? 'Unsigned review downloaded.' : 'Simulation passed at the observed block.') : 'Contract identity and balances checked.' })
    } catch (error) {
      if (id === generation.current) { setSnapshot(undefined); setReview(undefined); setNotice(problem(error)) }
    }
  }
  return <>
    <form className="panel wallet-open" onSubmit={event => { event.preventDefault(); void inspect() }}>
      <label>Vault address<input value={vault} placeholder="0x…" spellCheck={false}
        onChange={e => { invalidate(); onLocator({ ...locator, vault: e.target.value }) }} /></label>
      <label>Deployment evidence<input type="file" accept=".json,application/json" onChange={e => { invalidate(); onLocator({ ...locator, file: e.target.files?.[0] }) }} /></label>
      {file && <small>Selected file · {file.name}</small>}
      <button disabled={!file || !vault || busy}>{s ? 'Refresh agreement' : 'Open agreement'}</button>
    </form>
    <WalletNotice notice={notice} />
    {s && <><AgreementFacts s={s} account={account} /><section className="panel"><h2>Transaction review</h2>
      {available(s, account).map(kind => <button key={kind} disabled={busy} onClick={() => void inspect(kind)}>{actionNames[kind]}</button>)}
      {available(s, account).length === 0 && <p>No consent or funding call is available for this wallet at this block.</p>}
      {review && <div data-testid="review"><h3>{actionNames[review.kind]}</h3><Facts items={[
        ['Stage', 'Unsigned preparation'], ['Network', network + ' · ' + s.m.chainId], ['Effective sender', review.sender], ['Target', review.target],
        ['Native value', '0 ETH'], ['Token movement', review.amount], ['Recipient', review.recipient], ['Allowance', review.allowance],
        ['Revision', String(s.terms.revision)], ['Terms hash', s.hash], ['Simulation', s.safe && same(review.sender, s.terms.treasury) ?
          'Inner call simulated as the Safe. Two signatures and executor submission are still required.' : 'Direct call simulated from the selected wallet.'],
        ...('safeTxHash' in review.envelope ? [['Safe digest', review.envelope.safeTxHash], ['Safe nonce', String(s.safe?.nonce)]] as [string, string][] : []),
      ]} /><details><summary>Unsigned calldata and package</summary><pre>{wire(review.envelope)}</pre></details>
        <button disabled={busy} onClick={() => void inspect(review.kind, true)}>Revalidate and download</button></div>}
    </section></>}
  </>
}

/** Open the participant workspace independently from the disposable demo control service. */
export function WalletPage() {
  const provider = (window as Window & { ethereum?: Injected }).ethereum
  const wallet = useWallet(provider)
  const [network, setNetwork] = useState<Network>('local')
  const [locator, setLocator] = useState<Locator>({ vault: '' })
  const wrong = wallet.chain !== undefined && wallet.chain !== networks[network]
  return <><header><div className="top"><a className="brand" href="/wallet"><i aria-hidden="true">∪</i>Unison</a>
    <a href="/wallet?lifecycle">Local lifecycle</a><a href="/wallet">Agreement lookup</a><a href="/">Local demo controls</a></div></header><main className="wallet">
      <div className="title"><div><div className="context">Mock-asset agreement</div><h1>Wallet workspace</h1></div>
        <button disabled={!provider || wallet.notice?.state === 'pending'} onClick={() => void wallet.connect()}>{wallet.account ? 'Reconnect wallet' : 'Connect wallet'}</button></div>
      <section className="panel"><label>Environment <select value={network} onChange={e => { setLocator({ vault: '' }); setNetwork(e.target.value as Network) }}>
        <option value="local">Local Anvil · 31337</option><option value="sepolia">Unichain Sepolia · 1301</option></select></label>
        <Facts items={[['Connected wallet', wallet.account || 'Disconnected']]} /></section>
      {wallet.notice && <WalletNotice notice={wallet.notice} />}
      {!provider ? <WalletNotice notice={{ state: 'disconnected', text: 'Open this page in a browser with an injected Ethereum wallet.' }} /> :
        wrong ? <WalletNotice notice={{ state: 'wrong-network', text: 'Switch your wallet to ' + (network === 'local' ? 'Local Anvil' : 'Unichain Sepolia') + ' (' + networks[network] + ').' }} /> :
          new URLSearchParams(location.search).has('lifecycle') ? (provider && wallet.account && wallet.chain === 31337 ?
            <WalletLifecycle key={wallet.epoch} provider={provider} account={wallet.account}/> :
            <p>Connect an ordinary treasury, manager or Safe participant on the configured local chain.</p>) :
          wallet.chain !== undefined && <Workspace key={[wallet.epoch, network].join('/')} provider={provider} account={wallet.account} network={network} locator={locator} onLocator={setLocator} />}
    </main></>
}
