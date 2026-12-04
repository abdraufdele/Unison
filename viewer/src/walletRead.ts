import {
  createPublicClient, custom, decodeFunctionData, encodeAbiParameters, getContract,
  getContractAddress, hexToBytes, isAddress, isHash, keccak256, parseEventLogs, slice, stringToHex,
  zeroHash, type Address, type EIP1193Provider, type Hash, type Hex, type PublicClient,
} from 'viem'
import * as reads from './contracts'
import * as pins from './walletArtifacts'

export type Network = 'local' | 'sepolia'
export const networks = { local: 31337, sepolia: pins.sepolia.chainId } as const
const roles = ['vault', 'escrow', 'hook', 'core', 'token0', 'token1', 'adapter', 'quote', 'factory'] as const
type Role = typeof roles[number]
type SafeProfile = { proxy: Address; owners: Address[]; singleton: Address; helper: Address }
export type Evidence = {
  schema: string; status: string; mode: string; network: Network; chainId: number; treasury: Address; manager: Address
  runId: Hash; termsHash: Hash; anchor: { number: number; hash: string }; workflow?: string
  creationWorkflow?: string; localFaultDemo?: boolean; fixtureAssets?: boolean; addresses: Record<Role, Address>
  runtime: Record<Role, { keccak256: Hash }>; safeLocal?: SafeProfile
  create2: { factory: Address; address: Address; salt: Hash; initHash: Hash; flags: string }
  receipts: { step: string; receipt: { contractAddress: string | null; transactionHash: Hash; blockHash: Hash } }[]
}
export type Status = 'empty' | 'loading' | 'ready' | 'wrong-network' | 'unauthorized' | 'stale-state' | 'rejected-signature' | 'reverted' | 'pending' | 'disconnected'
export class WalletIssue extends Error {
  constructor(readonly state: Status, message: string) { super(message) }
}

/** Reject mismatched evidence before presenting contract data or preparing an action. */
export function check(ok: unknown, detail: string): asserts ok {
  if (!ok) throw new WalletIssue('stale-state', detail)
}

/** Compare parsed addresses without making checksum capitalization part of the identity. */
export function same(a?: string | null, b?: string | null) {
  return !!a && !!b && a.toLowerCase() === b.toLowerCase()
}

/** Use the currently injected transport. The deployment file supplies no RPC or signing service. */
export function publicReader(provider: EIP1193Provider): PublicClient {
  return createPublicClient({ transport: custom(provider, { retryCount: 0 }), cacheTime: 0, ccipRead: false })
}

/** Read only completed, mined operator manifests for the selected mock environment. */
export function parseEvidence(raw: string, network: Network, vault: string): Evidence {
  check(isAddress(vault), 'Enter a valid vault address.')
  let m: Evidence
  try { m = JSON.parse(raw) } catch { throw new WalletIssue('stale-state', 'Choose a valid deployment JSON file.') }
  check(m?.schema === 'unison.deployment.v1' && m.status === 'complete' && m.network === network &&
    m.chainId === networks[network] && (network === 'local' ? m.mode === 'local' : ['broadcast', 'fork-rehearsal'].includes(m.mode)),
    'The file must describe a completed deployment on the selected network.')
  check(roles.every(k => isAddress(m.addresses?.[k] ?? '') && isHash(m.runtime?.[k]?.keccak256 ?? '')) &&
    same(m.addresses.vault, vault) && isHash(m.runId ?? '') && isHash(m.termsHash ?? '') &&
    Number.isSafeInteger(m.anchor?.number) && m.anchor.number > 0 && /^[a-fA-F0-9]{64}$/.test(m.anchor.hash) &&
    Array.isArray(m.receipts) && !!m.create2, 'Vault, deployment anchor or runtime evidence is missing or mismatched.')
  return m
}

/** Authenticate the compiled runtime independently of file-supplied hashes, masking only compiler immutable slots. */
async function runtime(client: PublicClient, address: Address, name: keyof typeof pins.runtimes, blockNumber: bigint, exact?: Hash) {
  const code = await client.getCode({ address, blockNumber })
  check(code && code !== '0x' && (!exact || keccak256(code) === exact), 'Deployed code differs from its recorded identity.')
  const data = hexToBytes(code)
  const pin = pins.runtimes[name]
  for (const [start, length] of pin.slots) data.fill(0, start, start + length)
  check(keccak256(data) === pin.hash, 'Unsupported ' + name + ' runtime at the selected address.')
}

/** Authenticate the supported threshold proxy and re-read its owners, nonce, guard, modules and handler. */
async function readSafe(client: PublicClient, m: Evidence, blockNumber: bigint) {
  const profile = m.safeLocal
  if (!profile) {
    check(!(await client.getCode({ address: m.treasury, blockNumber })), 'Contract treasury requires supported Safe evidence.')
    return null
  }
  check(same(profile.proxy, m.treasury), 'Safe treasury binding changed.')
  const at = { blockNumber }
  await Promise.all([runtime(client, profile.proxy, 'SafeProxy', blockNumber),
  runtime(client, profile.singleton, 'SafeL2', blockNumber), runtime(client, profile.helper, 'CreateCall', blockNumber)])
  if (m.network === 'sepolia') check(same(profile.singleton, '0x29fcB43b46531BcA003ddC8FCB67FFE91900C762') &&
    same(profile.helper, '0x9b35Af71d77eaf8d7e40252370304687390A1A52'), 'Unexpected Sepolia Safe infrastructure.')
  const safe = getContract({ address: profile.proxy, abi: pins.SafeL2, client }).read
  const sentinel = '0x0000000000000000000000000000000000000001'
  const [owners, threshold, nonce, modules, singleton, guard, handler] = await Promise.all([
    safe.getOwners(at), safe.getThreshold(at), safe.nonce(at), safe.getModulesPaginated([sentinel, 1n], at),
    ...['0x0', keccak256(stringToHex('guard_manager.guard.address')), keccak256(stringToHex('fallback_manager.handler.address'))]
      .map(slot => client.getStorageAt({ address: profile.proxy, slot: slot as Hex, ...at })),
  ] as const)
  check(singleton && BigInt(singleton) === BigInt(profile.singleton) && owners.length === 3 && threshold === 2n &&
    profile.owners.length === 3 && owners.every((a, i) => same(a, profile.owners[i])) &&
    !modules[0].length && same(modules[1], sentinel) && guard === zeroHash && handler === zeroHash,
    'The Safe configuration differs from the supported plain 2-of-3 wallet.')
  return { owners, threshold, nonce }
}

/** Authenticate the actual CREATE route, compiled init code and revision-one vault event at canonical inclusion. */
async function verifyCreation(client: PublicClient, m: Evidence) {
  const vault = m.addresses.vault
  const found = m.receipts.filter(r => m.safeLocal ? r.step === 'create vault' : same(r.receipt.contractAddress, vault))
  check(found.length === 1, 'Expected one vault creation receipt.')
  const ref = found[0].receipt
  const [r, tx] = await Promise.all([client.getTransactionReceipt({ hash: ref.transactionHash }), client.getTransaction({ hash: ref.transactionHash })])
  check(r.status === 'success' && r.blockNumber <= BigInt(m.anchor.number) && r.blockHash === ref.blockHash &&
    tx.blockHash === r.blockHash && (await client.getBlock({ blockNumber: r.blockNumber })).hash === r.blockHash,
    'Vault creation receipt is stale or failed.')
  let init = tx.input
  if (m.safeLocal) {
    const p = m.safeLocal
    const parent = r.blockNumber - 1n
    const authorities = await readSafe(client, m, parent)
    check(authorities, 'Missing Safe authorities at vault creation.')
    const outer = decodeFunctionData({ abi: pins.SafeL2, data: tx.input })
    check(same(tx.to, p.proxy) && tx.value === 0n && outer.functionName === 'execTransaction' &&
      same(outer.args[0], p.helper) && outer.args[1] === 0n && outer.args[3] === 1, 'Unsupported Safe creation call.')
    const inner = decodeFunctionData({ abi: pins.CreateCall, data: outer.args[2] })
    check(inner.functionName === 'performCreate' && inner.args[0] === 0n, 'Wrong Safe CREATE helper call.')
    init = inner.args[1]
    const logs = r.logs.filter(l => same(l.address, p.proxy))
    const creates = parseEventLogs({ abi: pins.CreateCall, eventName: 'ContractCreation', logs })
    const successes = parseEventLogs({ abi: pins.SafeL2, eventName: 'ExecutionSuccess', logs })
    const safe = getContract({ address: p.proxy, abi: pins.SafeL2, client })
    const [to, value, data, operation, txGas, baseGas, gasPrice, gasToken, refundReceiver] = outer.args
    const digest = await safe.read.getTransactionHash(
      [to, value, data, operation, txGas, baseGas, gasPrice, gasToken, refundReceiver, authorities.nonce], { blockNumber: parent })
    check(creates.length === 1 && same(creates[0].args.newContract, vault) && successes.length === 1 &&
      successes[0].args.txHash === digest && successes[0].args.payment === 0n &&
      creates[0].logIndex < successes[0].logIndex, 'Missing Safe creation or execution confirmation.')
  } else {
    check(tx.to === null && same(tx.from, m.treasury) && same(r.contractAddress, vault), 'Wrong direct vault creator.')
  }
  const events = parseEventLogs({ abi: pins.AgreementVault, eventName: 'TermsPublished', logs: r.logs.filter(l => same(l.address, vault)) })
  check(events.length === 1 && events[0].args.revision === 1n &&
    keccak256(slice(init, 0, pins.vaultInit.size)) === pins.vaultInit.hash, 'Unsupported vault creation bytecode or first revision.')
}

/** Pin identity, phase, payments and custody reads to one header and recheck it before returning. */
export async function walletSnapshot(client: PublicClient, m: Evidence) {
  if (await client.getChainId() !== m.chainId) throw new WalletIssue('wrong-network', 'Switch the wallet to the selected network.')
  const block = await client.getBlock()
  const at = { blockNumber: block.number }
  const a = m.addresses
  const anchor = await client.getBlock({ blockNumber: BigInt(m.anchor.number) })
  check(anchor.hash === '0x' + m.anchor.hash && block.number >= anchor.number, 'Deployment anchor changed. Check for a reset or a different node.')
  const demoAssets = (m.workflow === 'forge-script' || m.creationWorkflow === 'browser-sepolia') && !m.localFaultDemo
  const types = {
    vault: 'AgreementVault', hook: 'ServiceHook', escrow: 'CompensationEscrow', factory: 'HookInstaller',
    quote: 'OpeningQuote', token0: demoAssets ? 'DemoToken' : 'CustodyToken', token1: demoAssets ? 'DemoToken' : 'CustodyToken',
    adapter: demoAssets || m.workflow === 'forge-script' ? 'DemoReference' : 'MockOpeningReferenceAdapter'
  } as const
  await Promise.all(Object.entries(types).map(([k, name]) => runtime(client, a[k as Role], name, block.number, m.runtime[k as Role].keccak256)))
  if (m.network === 'sepolia') {
    const pin = pins.sepolia
    check(same(a.core, pin.core) && block.number >= BigInt(pin.block) &&
      (await client.getBlock({ blockNumber: BigInt(pin.block) })).hash === pin.blockHash &&
      m.runtime.core.keccak256 === pin.coreHash && keccak256(await client.getCode({ address: a.core, ...at }) ?? '0x') === pin.coreHash,
      'Wrong Unichain Sepolia header or PoolManager.')
  } else await runtime(client, a.core, 'PoolManager', block.number, m.runtime.core.keccak256)
  await verifyCreation(client, m)
  const v = getContract({ address: a.vault, abi: [...reads.AgreementVault, ...pins.AgreementVault], client }).read
  const h = getContract({ address: a.hook, abi: [...reads.ServiceHook, ...pins.ServiceHook], client }).read
  const e = getContract({ address: a.escrow, abi: reads.CompensationEscrow, client }).read
  const [terms, hash, initialHash, phase, consentT, consentM, principal0, principal1, liquidity, qualification, persisted, projected,
    funded, earned, claimed, unpaid, refundable, refunded, hv, core, pool, ev, token, recipientT, recipientM, safe, start, end, stop] = await Promise.all([
      v.currentTerms(at), v.termsHash(at), v.termsHash({ blockNumber: anchor.number }), v.state(at), v.treasuryAcceptedRevision(at),
      v.managerAcceptedRevision(at), v.fundedPrincipal0(at), v.fundedPrincipal1(at), v.positionLiquidity(at), h.qualification(at),
      h.qualifyingSeconds(at), h.projectedSeconds(at), e.fundedBudget(at), e.earned(at), e.claimed(at), e.reserved(at),
      e.refundable(at), e.refunded(at), h.vault(at), h.poolManager(at), h.poolId(at), e.vault(at), e.paymentToken(at),
      e.treasuryRecipient(at), e.managerRecipient(at), readSafe(client, m, block.number), v.start(at), v.scheduledEnd(at), v.effectiveStop(at),
    ])
  const b = terms.bindings, p = terms.parameters, plan = m.create2
  const poolId = keccak256(encodeAbiParameters([{ type: 'address' }, { type: 'address' }, { type: 'uint24' }, { type: 'int24' }, { type: 'address' }],
    [a.token0, a.token1, p.fee, p.tickSpacing, a.hook]))
  check(initialHash === m.termsHash && terms.agreementId === m.runId && terms.chainId === BigInt(m.chainId) &&
    same(terms.vault, a.vault) && same(terms.treasury, m.treasury) && same(terms.manager, m.manager) &&
    same(terms.treasuryRecipient, recipientT) && same(recipientT, m.treasury) && same(terms.managerRecipient, recipientM) &&
    same(recipientM, m.manager) && same(hv, a.vault) && same(ev, a.vault) && same(token, a.token1) &&
    same(b.poolManager, a.core) && same(core, a.core) && same(b.escrow, a.escrow) && same(b.hook, a.hook) &&
    same(b.token0, a.token0) && same(b.token1, a.token1) && same(b.referenceSource, a.adapter) && same(b.referenceAdapter, a.adapter) &&
    same(getContractAddress({ from: a.vault, nonce: 1n }), a.quote) && same(plan.factory, a.factory) && same(plan.address, a.hook) &&
    same(getContractAddress({ opcode: 'CREATE2', from: a.factory, salt: plan.salt, bytecodeHash: plan.initHash }), a.hook) &&
    (BigInt(a.hook) & 0x3fffn) === 0x840n && poolId === pool && p.fee === 3000 && p.tickSpacing === 60,
    'Agreement terms, pool or custody bindings differ from the deployment.')
  const balances = await Promise.all([a.token0, a.token1].map(async address => {
    const t = getContract({ address, abi: [...reads.CustodyToken, ...pins.CustodyToken], client }).read
    const [decimals, allowance, escrowAllowance, treasury, manager, vault, escrow, core] = await Promise.all([
      t.decimals(at), t.allowance([m.treasury, a.vault], at), t.allowance([m.treasury, a.escrow], at),
      ...[m.treasury, m.manager, a.vault, a.escrow, a.core].map(owner => t.balanceOf([owner], at)),
    ] as const)
    check(decimals === 6, 'Unsupported token decimals.')
    return { allowance, escrowAllowance, treasury, manager, vault, escrow, core }
  }))
  check((await client.getBlock(at)).hash === block.hash && await client.getChainId() === m.chainId, 'Observation changed during the read.')
  return {
    m, a, block, terms, hash, phase, consentT, consentM, principal0, principal1, liquidity, qualification, persisted, projected,
    funded, earned, claimed, unpaid, refundable, refunded, safe, balances, start, end, stop
  }
}
export type WalletSnapshot = Awaited<ReturnType<typeof walletSnapshot>>
