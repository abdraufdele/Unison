import {
  BaseError, decodeErrorResult, encodeFunctionData, getContract, hashTypedData, zeroAddress,
  type Address, type Hex, type PublicClient,
} from 'viem'
import { AgreementVault as readVault } from './contracts'
import * as abi from './walletArtifacts'
import { check, same, WalletIssue, type WalletSnapshot } from './walletRead'

const fields = [
  { name: 'to', type: 'address' }, { name: 'value', type: 'uint256' }, { name: 'data', type: 'bytes' },
  { name: 'operation', type: 'uint8' }, { name: 'safeTxGas', type: 'uint256' }, { name: 'baseGas', type: 'uint256' },
  { name: 'gasPrice', type: 'uint256' }, { name: 'gasToken', type: 'address' }, { name: 'refundReceiver', type: 'address' },
  { name: 'nonce', type: 'uint256' },
] as const
export const actionNames = { accept: 'Accept current terms', approveA: 'Approve exact A', approveB: 'Approve exact B', fund: 'Fund agreement' }
export type Action = keyof typeof actionNames

/** Serialize all ABI quantities losslessly for review and the existing operator package format. */
export function wire(value: unknown) {
  return JSON.stringify(value, (_, item) => typeof item === 'bigint' ? item.toString() : item, 2)
}

/** Distinguish an owner signing for the Safe from the address actually controlling principal. */
export function walletRole(s: WalletSnapshot, account?: Address) {
  if (same(account, s.terms.manager)) return 'Manager'
  if (s.safe?.owners.some(owner => same(owner, account))) return 'Safe owner'
  if (!s.safe && same(account, s.terms.treasury)) return 'Treasury'
  return 'Observer'
}

/** Match current consent and exact funding preconditions, including independently held compensation. */
export function available(s: WalletSnapshot, account?: Address): Action[] {
  const role = walletRole(s, account), p = s.terms.parameters
  if (role === 'Observer' || s.block.timestamp >= s.terms.activationCutoff) return []
  if (s.phase === 0 && (role === 'Manager' ? s.consentM : s.consentT) !== s.terms.revision) return ['accept']
  if (s.phase !== 1 || role === 'Manager') return []
  const amounts = [p.inventory0, p.inventory1 + p.budget]
  const actions: Action[] = []
  if (s.balances[0].allowance === 0n) actions.push('approveA')
  if (s.balances[1].allowance === 0n) actions.push('approveB')
  if (s.balances.every((b, i) => b.allowance === amounts[i] && b.treasury >= amounts[i])) actions.push('fund')
  return actions
}

/** Prepare the same single treasury CALL used by the operator and compare both Safe digest calculations. */
async function safePackage(client: PublicClient, s: WalletSnapshot, kind: Action, to: Address, data: Hex,
  description: string, effects: object) {
  const safe = s.safe!
  const transaction = {
    to, value: '0', data, operation: '0', safeTxGas: '0', baseGas: '0', gasPrice: '0',
    gasToken: zeroAddress, refundReceiver: zeroAddress, nonce: String(safe.nonce)
  }
  const message = { ...transaction, value: 0n, operation: 0, safeTxGas: 0n, baseGas: 0n, gasPrice: 0n, nonce: safe.nonce }
  const digest = hashTypedData({
    domain: { chainId: s.m.chainId, verifyingContract: s.terms.treasury }, types: { SafeTx: fields },
    primaryType: 'SafeTx', message
  })
  const contract = getContract({ address: s.terms.treasury, abi: abi.SafeL2, client })
  const actual = await contract.read.getTransactionHash([to, 0n, data, 0, 0n, 0n, 0n, zeroAddress, zeroAddress, safe.nonce],
    { blockNumber: s.block.number })
  check(actual === digest, 'Safe transaction digest differs from the onchain hash.')
  return {
    schema: kind === 'accept' ? 'unison.safe-accept.v1' : 'unison.safe-funding.v1', chainId: String(s.m.chainId),
    runId: s.m.runId, safe: s.terms.treasury, vault: s.a.vault, manager: s.terms.manager, owners: safe.owners,
    threshold: String(safe.threshold), deploymentBlockHash: '0x' + s.m.anchor.hash, revision: String(s.terms.revision),
    termsHash: s.hash, transaction, safeTxHash: digest, observation: { number: String(s.block.number), hash: s.block.hash },
    action: description, ...(kind === 'accept' ? {} : { kind, effects })
  }
}

/** Derive review fields from verified terms, simulate the effective caller and bind the proposal to this observation. */
export async function prepareReview(client: PublicClient, s: WalletSnapshot, account: Address, kind: Action) {
  check(available(s, account).includes(kind), 'This action is unavailable at the current revision or allowance.')
  const role = walletRole(s, account), useSafe = role === 'Safe owner'
  const sender = useSafe ? s.terms.treasury : account
  const p = s.terms.parameters
  let target = s.a.vault, amount = '0 tokens', recipient = 'No transfer', allowance = 'No allowance change'
  let description = '', data: Hex, effects: Record<string, unknown> = {}
  if (kind === 'accept') {
    data = encodeFunctionData({ abi: abi.AgreementVault, functionName: 'accept', args: [s.hash] })
    description = `Record the Safe treasury's consent to AgreementVault revision ${s.terms.revision} with terms hash ${s.hash}. Transfer 0 ETH. Approve no tokens.`
  } else {
    const balances = Object.fromEntries(s.balances.map((b, i) => ['token' + i, {
      safe: b.treasury, manager: b.manager, vault: b.vault, escrow: b.escrow, core: b.core
    }]))
    effects = {
      activationCutoff: s.terms.activationCutoff, custody: {
        principal: [s.principal0, s.principal1], budget: s.funded,
        start: s.start, end: s.end, position: await getContract({ address: s.a.vault, abi: readVault, client }).read.positionId({ blockNumber: s.block.number }),
        managerRevision: s.consentM, balances, allowances: s.balances.map(b => b.allowance), escrowAllowances: s.balances.map(b => b.escrowAllowance)
      }
    }
    if (kind === 'fund') {
      data = encodeFunctionData({ abi: abi.AgreementVault, functionName: 'fund', args: [s.hash] })
      amount = `${p.inventory0} A + ${p.inventory1} B principal and ${p.budget} B compensation (base units)`
      recipient = `Vault ${s.a.vault} · Escrow ${s.a.escrow}`
      allowance = `Vault may pull ${s.balances[0].allowance} A and ${s.balances[1].allowance} B base units`
      description = `Fund revision ${s.terms.revision}: send ${p.inventory0} A and ${p.inventory1} B base units to vault ${s.a.vault}, and ${p.budget} separate B base units to escrow ${s.a.escrow}.`
      Object.assign(effects, { principal0: p.inventory0, principal1: p.inventory1, budget: p.budget, escrow: s.a.escrow })
    } else {
      const i = kind === 'approveA' ? 0 : 1, next = i === 0 ? p.inventory0 : p.inventory1 + p.budget
      target = i === 0 ? s.a.token0 : s.a.token1
      data = encodeFunctionData({ abi: abi.CustodyToken, functionName: 'approve', args: [s.a.vault, next] })
      allowance = `${s.balances[i].allowance} → ${next} base units for vault ${s.a.vault}`
      description = `Set token ${target} allowance for vault ${s.a.vault} from ${s.balances[i].allowance} to ${next} base units.`
      Object.assign(effects, { token: target, spender: s.a.vault, allowanceBefore: s.balances[i].allowance, allowanceAfter: next })
    }
  }
  try {
    await client.call({ account: sender, to: target, data, value: 0n, blockNumber: s.block.number })
  } catch (error) {
    const cause = error instanceof BaseError ? error.walk(e => !!e && typeof e === 'object' && 'data' in e && typeof e.data === 'string') : undefined
    let reason = ''
    if (cause && 'data' in cause) {
      try { reason = decodeErrorResult({ abi: [...abi.AgreementVault, ...abi.CustodyToken], data: cause.data as Hex }).errorName } catch { /* Unknown selector. */ }
    }
    if (reason || (error instanceof BaseError && /revert/i.test(error.shortMessage)))
      throw new WalletIssue('reverted', 'Contract simulation reverted.' + (reason ? ' ' + reason : ''))
    throw new WalletIssue('stale-state', 'The wallet RPC could not simulate this pinned call. Refresh and retry.')
  }
  const envelope = useSafe ? await safePackage(client, s, kind, target, data, description, effects) :
    {
      chainId: s.m.chainId, from: account, to: target, data, value: '0x0', revision: String(s.terms.revision), termsHash: s.hash,
      runId: s.m.runId, vault: s.a.vault, observation: { number: String(s.block.number), hash: s.block.hash }
    }
  check((await client.getBlock({ blockNumber: s.block.number })).hash === s.block.hash, 'The simulation block changed.')
  return {
    kind, target, amount, recipient, allowance, sender, account, envelope,
    commitment: wire([account, s.m.chainId, s.m.runId, s.a.vault, s.hash, kind, sender, target, data, safeNonce(envelope), effects])
  }
}

/** A new Safe nonce invalidates the review even when inner calldata is identical. */
function safeNonce(envelope: object) {
  return 'safeTxHash' in envelope ? envelope.safeTxHash : null
}
