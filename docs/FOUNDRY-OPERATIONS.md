# Foundry deployment and operations

The network entry points create one C1 vault, its separate compensation escrow and bound service hook. The treasury sends the vault CREATE directly. Revision one contains empty hook and escrow placeholders. The script mines the salt from the current ServiceHook creation bytecode, deploys through the dedicated HookInstaller, revises the draft and initializes its fixed-fee pool. Revision two has zero consent, funding and position liquidity. The vault's immutable OpeningQuote is its first constructor child. Only the local entry point creates a PoolManager.

## Build and rehearse

Use the pinned Linux setup and installed Python requirements from the repository root. Each deployment and interaction is constructed by its Solidity script. The Python wrapper handles signer transport, journaling and independent receipt reconciliation.

```sh
make init prerequisites foundry-build
make foundry-rehearse
make foundry-fork NETWORK=sepolia
make foundry-fork NETWORK=mainnet
```

The rehearsal starts disposable Anvil processes with random accounts. Each selected Solidity operation runs in a separate Forge invocation as one actor. The fork runner restricts the upstream relay to reads and sends transactions only to its own Anvil IPC socket. The mainnet fork uses separately created stand-ins to exercise the external-dependency configuration. The local fault case deliberately selects the separate adversarial CustodyToken fixture. Regular local and Sepolia demo deployments use fixed-supply DemoToken and a publisher-bound DemoReference. The runner prints the ignored evidence directory with manifests, transaction journals, actual balances and results.

## Deploy a local draft

Start `make local-node` in another terminal. The local RPC must be loopback Anvil. Select the first two **public addresses** returned by the node. The following commands assume Bash, the pinned tools and a new manifest filename.

```sh
export NETWORK=local CONFIG=config/local.json ETH_RPC_URL=http://127.0.0.1:8545
mapfile -t actors < <(cast rpc eth_accounts | python3 -c 'import json,sys; print(*json.load(sys.stdin), sep="\n")')
export UNISON_TREASURY="${actors[0]}" UNISON_MANAGER="${actors[1]}"
export RUN_ID="0x$(openssl rand -hex 32)" MANIFEST=".local/ops/draft-${RUN_ID}.json"
make foundry-config
make foundry-simulate-local MANIFEST=".local/ops/preview-${RUN_ID}.json"
make foundry-deploy-local
make foundry-verify
make foundry-action ACTION=read
```

## Local Safe treasury acceptance

Run `make init prerequisites build` with the pinned toolchain, then `make safe-rehearse` for an isolated end-to-end run. It starts its own disposable Anvil, mines the draft, accepts, funds and activates, checks failure and replay cases, saves receipts to the reported ignored directory, and stops the node. Use `make safe-rehearse-funding` to exercise the funding/opening cases after a fresh threshold acceptance. The following commands allow each actor to operate separately on a running local node.

```sh
mkdir -p .local/ops
export SAFE_RUN="$(mktemp -d "$PWD/.local/ops/accept-XXXXXX")"
export IPC="$SAFE_RUN/node.ipc" MANIFEST="$SAFE_RUN/manifest.json" PACKAGE="$SAFE_RUN/accept.json"
# In a second terminal with the same IPC value, run: make local-node PORT=0 IPC="$IPC"
make safe-draft-local
make safe-prepare
make -s safe-inspect
```

The demo executor and manager are node accounts 0 and 1. The next three accounts own the Safe. Each signer opens the same manifest and package, independently runs `make -s safe-inspect`, reviews the chain, vault, Safe, revision/hash, operation, calldata, zero value and reimbursement fields, then supplies the displayed digest and their own public address. Use a fresh output file for each signature. The local fixture uses Anvil's EIP-712 RPC on an owner-private IPC socket. Signing with `ACCOUNT=<matching Foundry keystore name>` uses Cast's raw-digest signer. The rehearsal exercises the disposable RPC signer.

```sh
# First owner, after inspection
make safe-sign OWNER="<first owner address>" REVIEWED_DIGEST="<reviewed hash>" SIGNATURE="$SAFE_RUN/a.json"
# Second owner, after their own inspection
make safe-sign OWNER="<second owner address>" REVIEWED_DIGEST="<reviewed hash>" SIGNATURE="$SAFE_RUN/b.json"
# Executor, with the two saved signature files
make safe-execute-local SIGNATURE_A="$SAFE_RUN/a.json" SIGNATURE_B="$SAFE_RUN/b.json"
make -s safe-verify
```

**Package.** `unison.safe-accept.v1` is JSON with decimal-string integers, checksummed addresses and hex bytes. It identifies the deployment by chain ID, run ID, deployment block hash, Safe and vault. It includes the manager, owners, threshold, current revision/terms hash, observation block number/hash and readable action. Its `transaction` is the ten-field Safe v1.4.1 message. The target is the vault, operation is CALL, and data is `0xe4725ba1` followed by exactly one current terms hash. Value, gas fields, gas token and refund receiver are zero. Each stage regenerates the package and compares the EIP-712 digest against the deployed Safe at the observed block. Signing and execution also recheck live state. Detached `unison.safe-accept.v1.signature` files contain the digest, owner and one 65-byte low-s EOA signature with v=27/28. The executor recovers both owners and sorts the signatures by address.

**Commitments.** Safe enforces its chain/proxy domain, transaction fields, nonce and threshold. The vault enforces the expected terms hash, role and open consent window. The observation block, explanation and displayed ownership summary guide review. The observation time gives the signatures no extra expiry. The Safe nonce orders its signed calls. The executor nonce identifies the outer transaction and its possible replacement. The proxy's EVM account nonce participates in vault creation only.

**Verification and restart.** Successful acceptance requires canonical inclusion, exact outer input, `ExecutionSuccess` for the recomputed digest, the vault's `PartyAccepted` event for this treasury and revision, consent changing from zero, and the correct Safe nonce increment. At the parent and receipt blocks the verifier compares principal, escrow budget, manager consent, activation, position, token balances and allowances. Keep the manifest and its sibling `safe-<digest>.submission.json` together. The executor reserves that journal before submission and records the hash before waiting. After a timeout, run `safe-verify`. It resolves a missing hash by recorded executor/nonce and exact input over at most 256 local blocks. A pending, missing, replaced or ambiguous result requires manual reconciliation. Preserve the journal. A confirmed outer revert leaves the Safe nonce available. An inner failure consumes it. Inspect state and prepare fresh signatures for changed bytes or nonce. Normal execution preserves any previous intent for the same digest. For a confirmed status-zero receipt, `make safe-retry-local` revalidates the package, signatures, live nonce and state, reconciles the prior intent and archives its receipt before sending with a new executor nonce. An unresolved submission blocks this retry.

The supported deployment profile is the unfunded Safe-owned mock draft created by `safe-draft-local`. The existing deployment manifest retains all infrastructure, nested vault creation, hook installation and binding receipts. An interrupted draft keeps its partial journal for inspection. Automatic draft resumption and public Safe execution remain pending. [Local execution evidence](DEVELOPMENT-EVIDENCE.md#mined-local-safe-acceptance)

## Local Safe funding and activation

Start from the verified Safe draft and completed treasury consent above. Have the manager review the current revision and hash. Set `TERMS` to that exact hash. The independent local manager sends its own acceptance from its node account. Retain the returned receipt. Both acceptances must match the current revision before the operator prepares an approval or funding package.

```sh
make safe-manager-accept-local TERMS="$TERMS"
export ACTION=approveA PACKAGE="$SAFE_RUN/approveA.json"
make safe-prepare
make -s safe-inspect
```

Use the separate owner inspection/signing and executor commands above, with fresh signature filenames for **each** package. Run `make safe-verify` after execution. Repeat this sequence in order with `ACTION=approveB PACKAGE="$SAFE_RUN/approveB.json"`, then `ACTION=fund PACKAGE="$SAFE_RUN/fund.json"`. The new actions use `unison.safe-funding.v1` and detached `unison.safe-funding.v1.signature` files. Each package carries its named action, terms, exact Safe fields and digest, readable effects, custody and allowance snapshot, and observation block. Existing acceptance packages retain their v1 encoding.

| Typed action | Target and effect to review |
|---|---|
| `approveA`, `approveB` | Target the bound token. The spender is the vault on every pull in `AgreementVault.fund`. Read the signed terms' base-unit inventories and budget. A needs 2,000,000,000. B needs 2,100,000,000. The escrow receives the last 100,000,000 B. No approval is due to the escrow. |
| `revokeA`, `revokeB` | Explicitly set the selected vault allowance to zero. An exact existing grant can be used directly for funding. A different nonzero grant requires separate revocation, verification and review before approving the exact amount. |
| `fund` | One Safe CALL to `fund(termsHash)` pulls principal A/B into the vault and a separate B budget into escrow. Verify the vault's `Funded`, escrow's `BudgetCredited`, funded state, exact receipts and consumed allowances. Each previously mined approval persists if funding fails. |

The ERC-20 bytes commit to token, spender and amount. The operator checks the displayed terms and revision again before submission. An existing allowance survives a revision, cancellation, cutoff or failed pull until the token records spending or revocation. A package or observation timestamp gives the allowance no expiry. This workflow supports the verified local exact-transfer token fixture. If a revision replaces the token or the deployment no longer passes verification, review any old token/vault grant directly in the Safe and revoke it there.

**Opening.** On the owned mock fixture, publish a fresh parity observation and inspect the opening before preparing activation.

```sh
make safe-refresh-local TERMS="$TERMS"
make -s safe-preview
export ACTION=activate PACKAGE="$SAFE_RUN/activate.json"
make safe-prepare
make -s safe-inspect
```

Collect the two signatures separately, execute and verify as above. Preview pins the block and current reference/band. Once funded it includes the vault's full preflight, actual core price/tick, seed and available custody. Preparing, signing and sending recheck eligibility. Changed observations require fresh inspection. The onchain activation commits the terms hash and uses its execution-time observation and core state. The 60-second maximum reference age and exclusive activation cutoff apply at execution. Service starts at the mined activation timestamp. A live, newly refreshed observation can enable another attempt before cutoff. An unactivated agreement can be cancelled by the treasury before cutoff or by anyone at/after cutoff. Funded principal is then recoverable by a separate treasury idle withdrawal and unearned escrow B by a separate refund to the treasury. The [closeout commands](#local-safe-closeout-and-recovery) perform each recovery separately.

**Concurrent receipts.** Verification matches the exact outer input, expected Safe outcome/hash and action-specific logs. Custody, allowances, nonces, core position and clock reads are pinned to the parent or receipt block. For other transactions in that block the verifier checks local call traces for overlap with the agreement, Safe, core, tokens and other bound accounts. Disjoint siblings allow attribution. Overlap or unavailable evidence leaves the effect inconclusive, even if the Safe emitted success. The local trace budget is 64 transactions per block and 1,024 trace entries per sibling. When the message reports Safe success with inconclusive effects, the Safe has executed the signed transaction. Preserve its journal and investigate the other transaction's effects. Only a reconciled outer revert qualifies for the retry command. [Funding and opening evidence](DEVELOPMENT-EVIDENCE.md#mined-local-safe-funding-and-activation)

## Local Safe closeout and recovery

Use the same owned IPC, manifest and verified deployment as for funding. Choose one action and a fresh package filename. Preparation and inspection read chain state. Each package identifies the chain, vault, revision and observation block. Review its exact target, calldata, sender or Safe nonce, fixed recipient, position, idle balances and escrow rights. All token amounts use base units. The claimable and refundable estimates use the block's projected qualifying seconds.

| `ACTION` | Local submission | Contract effect |
|---|---|---|
| `terminate` | Two Safe owners and executor | While active, checkpoint at execution and stop manager authority. A proposal or two signatures alone leave the agreement active. |
| `cancel` | Two Safe owners and executor | Cancel an unactivated draft, accepted or funded agreement before cutoff. Principal and compensation stay in their separate custodies. |
| `cancelAfterCutoff` | Executor EOA | From the exact cutoff anyone can call the same vault `cancel()` on an unactivated agreement. |
| `finalizeExpiry` | Executor EOA | Anyone can record the scheduled stop after effective expiry. Service and manager authority already ended at the scheduled boundary. |
| `exitLiquidity` | Two Safe owners and executor | Remove the remaining identified position into the vault. The package estimates principal at the observed price. The receipt distinguishes actual principal and LP fees. |
| `withdrawIdle` | Two Safe owners and executor | Transfer the vault's current idle A and B to the Safe after close or cancellation. This operation is separate from exit. |
| `claim` | Manager EOA | Anyone can trigger the transfer of earned unpaid B to the fixed manager. The local command submits from the manager. |
| `refund` | Executor EOA | Anyone can return final unearned B to the fixed Safe. Earned unpaid B stays in escrow. |

For example, prepare and inspect an early termination.

```sh
export ACTION=terminate PACKAGE="$SAFE_RUN/terminate.json"
make safe-prepare
make -s safe-inspect
```

For each protected action, use the two individual `safe-sign` invocations described above, then `make safe-execute-local` and `make safe-verify`. For a permissionless action, prepare and inspect the EOA call, then submit it explicitly.

```sh
export ACTION=refund PACKAGE="$SAFE_RUN/refund.json"
make safe-prepare
make -s safe-inspect
make safe-execute-direct-local
make -s safe-verify
```

The `unison.safe-closeout.v1` package carries the exact zero-value contract call. Protected calls contain the signed Safe fields and checked digest. Permissionless packages identify the submitting local account and its EOA nonce in `directTransaction`. Anvil signs on explicit EOA submission. None of these selectors accepts a recipient, price bound, expected payout, terms hash or deadline. The contract fixes the recipients and uses execution-time balances and service. Inspection rechecks terms, caller, nonce and action-specific state. A changed position identity or liquidity requires a new review. Pool price and estimated proceeds can move while the owners sign. An independent manager claim can settle while the Safe owners consider principal recovery. The operator cannot revoke existing signatures. An exit can realize different asset quantities as the pool price changes.

After a timeout, keep the package and submission journal and run `make safe-verify`. Both sender paths reconcile canonical inclusion, exact input, relevant events and parent/receipt-block state. Permissionless journals use the EOA address and nonce. On a mined EOA revert, verify the receipt, resolve the cause and prepare a fresh package at the current sender nonce. For a Safe outer revert use the documented `safe-retry-local` procedure. Safe inner failure consumes its nonce. When an execution succeeded but a sibling transaction prevents effect attribution, keep the journal and investigate the shared block. Resending would authorize another operation. The [local trace bounds](#local-safe-funding-and-activation) apply to both paths.

Claim, refund, exit and withdrawal each have their own transaction. Payment failure can leave an earned reserve while principal exits and the unearned portion returns separately. Principal recovery still requires a Safe quorum, working custody tokens, PoolManager and chain. Anyone can finalize expiry, and neither that caller nor the manager can redirect principal.

Run `make safe-rehearse-closeout` for the local scenarios, or set `SCENARIO` to `draft`, `cutoff`, `early`, `expiry`, `manager-failure` or `refund-failure` for one deployment. The owned rehearsal mines one-second blocks and advances explicitly to the consent, service and expiry boundaries. Allow the full 30-second adjustment cooldown after a mined manager action. In the ordinary-wallet rehearsal, a publication stamped with its parent block time is deliberately delayed 61 seconds to verify the reference-age rejection. The closeout rehearsal retains local receipts in the reported ignored directory. [Closeout execution evidence](DEVELOPMENT-EVIDENCE.md#mined-local-safe-closeout-and-recovery)

## Pinned Safe operator rehearsal on Unichain Sepolia

From the pinned setup (`make init prerequisites build`), run `make safe-fork-sepolia`. For a single closeout, pass `SCENARIO=early`, `expiry`, `cutoff`, `manager-failure` or `refund-failure`. The driver uses the existing typed Safe and EOA Make commands. It starts and stops its own loopback Anvil with random disposable accounts, a private IPC path and Karst execution rules. Supply `UNISON_RPC_URL` privately if overriding the configured HTTPS archive provider. Upstream requests are reads. All signing, setup transactions, fixture controls and operator submissions use local IPC.

Before starting a fork the driver checks chain 1301, block 68,880,930 and its configured hash, PoolManager runtime and a historical `extsload`, plus the official v1.4.1 SafeL2, proxy factory and CreateCall runtimes. The fork then checks its own header, metadata, Anvil instance, hardfork and the inherited code. It creates a new threshold proxy through the inherited factory. Each operator invocation binds the package to this instance, IPC identity, manifest, anchor and run. The mock six-decimal A/B, mock parity reference, hook installer and trader router are fork-local fixtures. Reserve, payment and exit checks use the real forked core. [Network configuration](../config/sepolia.json) · [Safe release pins](DEPENDENCIES.md)

The early branch sends the manager’s bounded one-unit add through the existing `ManagePosition.s.sol` Foundry script with its own actor, terms, position and order limits. A separate disposable trader sends a typed `ComparisonRouter.order` with Cast over the checked IPC. The harness mints the trader’s mock B and approves the fixture router. The expiry branch uses the same router ABI directly. Time advancement, observation publication and recipient-specific transfer faults belong to the harness. The operator’s usual preflight rejects a faulted payment. Only the harness forces that transaction to mine and checks the failed receipt.

The reported ignored directory contains the pin observations, common deployment manifest, packages, journals, full submitted receipts and per-scenario summaries. Funding runs once. Cancellation uses a funded snapshot. Opening runs once, then the active scenarios use separate branches of that head. A branch is verified before restoration and retains its original receipts on disk. Its `branch-start.json` records the instance, starting state and parent head. Its `branch-end.json` records the terminal head, whether the driver restored the snapshot and the resulting head. An interrupted branch can lack its end record. A competing branch can reuse the same block number, executor nonce or Safe nonce. Read hashes, balances and intervals within their named branch.

For an interrupted submission, use the journal and canonical inclusion on the still-running instance to reconcile nonce, receipt and product effects. Preserve the directory if the node has exited. A one-scenario rerun creates a new instance and deployment. Already executed branches retain their own evidence. Missing historical state, rate limits and transport timeouts can prevent fork reads. A mismatched pin or runtime stops admission. The upstream forwarding allowlist excludes signing and submission methods. Sibling trace and attribution limits from the local workflow still apply. [Fork execution evidence](DEVELOPMENT-EVIDENCE.md#pinned-sepolia-safe-operator-rehearsal)

## Read-only trade-sized position preview

Run the reader against a completed deployment manifest and its recorded endpoint. Use `IPC=/path/to/node.ipc` for a still-running IPC deployment. For HTTP, select its usual `NETWORK`, `CONFIG` and RPC. Historical reads require code, contract calls and storage at the requested height. A saved receipt from a retired fork cannot supply that state.

```sh
make -s trade-preview MANIFEST=.local/ops/local.json BLOCK=latest MOVEMENT_BPS=100
make -s trade-preview MANIFEST=.local/ops/local.json BLOCK=latest MOVEMENT_BPS=100 INPUT0=100000000 INPUT1=100000000
```

`BLOCK` accepts a height, canonical hash or `latest`. The command pins the header, verifies the deployment bindings there and checks the hash again before returning. `MOVEMENT_BPS` is an integer from 0 through 10,000. For price P in whole token1 per whole token0, the marginal limits are P × (1 − bps/10,000) for token0 input and P × (1 + bps/10,000) for token1 input. The calculation takes the square root and rounds the Q96 limit inward, then clips to the actual LP edge. Omit either gross input to size that direction to its limit. Supply an unsigned base-unit amount up to 2^255 to model a capped exact-input order. The C1 pair has six decimals on both sides.

**Result schema** `unison.trade-preview.v1` returns decimal strings for integers and numerator/denominator strings for exact ratios. It identifies the chain, block/hash, vault, pool, tokens, stored tick, slot0 sqrt price and LP fee. The position carries owner, ticks, salt, vault position ID, core key and actual core liquidity. Each direction reports input/output token indexes, requested/gross/unfilled input, fee, net input, output, effective fee pips, limiting factor and target/ending sqrt prices. A null requested input means size to capacity. A null `bindingLimit` denotes no active depth. A price or range limit takes precedence when the input exactly reaches it.

`marginalPriceChangeBps` measures the signed change in ending pool price. `averagePrice1Per0` uses the actual gross input and output. `feeInclusiveShortfallBps` measures how much output is lost against exchanging that gross input at the initial marginal price, in the trade’s own direction. An undefined ratio is null. In a parity example, 100 B gross buys 99.600698 A. The fee-inclusive shortfall is 39.9302 bps even though the ending marginal price moves only about +19.95 bps.

The hypothetical contains only the managed position. It rounds input up, output down and the effective fee per core swap step, including empty bitmap word boundaries. The stored tick determines active range membership. No installed liquidity, a retired position, an out-of-range stored tick, an edge, zero movement, zero input and dust have explicit reasons. Service qualification and its failure bits are reported separately. An in-range position can still supply depth after service stops and before exit. Uninitialized pools return an unavailable result. Failed identity or historical reads exit nonzero. Whole-pool routing, execution guarantees, fair value and attribution of manager contribution are outside this model. [Executed examples](DEVELOPMENT-EVIDENCE.md#isolated-position-trade-preview)

## Independent invoice verification

Use the pinned checkout and compiled C1 artifacts. Safe statements also require the four verified v1.4.1 release artifacts prepared by the existing setup. Supply your own chain ID, vault address and **vault creation** block number and hash from a trusted deployment record. Set `UNISON_INVOICE_RPC` privately to an absolute IPC socket or archive HTTP(S) endpoint. The verifier opens the saved file directly. It needs neither the demo server, a signer, a manifest nor its producer's cache. Choose an independent observation hash when checking a particular invoice cutoff. Without `AS_OF_HASH` a sender can choose an earlier canonical observation.

```sh
make -s verify-invoice STATEMENT=invoice.json CHAIN=31337 VAULT="$VAULT" \
  DEPLOYMENT_BLOCK="$CREATION_HEIGHT" DEPLOYMENT_HASH="$CREATION_HASH" AS_OF_HASH="$OBSERVATION_HASH"
```

Use `HUMAN=1` for a settlement summary. The default JSON schema is `unison.invoice-verification.v1`. `coverage` identifies the chain, vault, verified headers, receipts and log counts. `references` lists canonical product events in order with their block, transaction and log identity. `reconstructed` contains the terms hash, funding height, core position history, clipped intervals, rights, withdrawals in token0/token1 order and token custody. Interval event indexes refer to `references`. Chain integers use decimal strings. Amounts use token base units. `differenceCount` counts discrepancies, `differences` lists up to 64 field paths with expected and supplied values, and `finding` identifies a blocking field or evidence gap. Descriptive producer text and its endpoint are unauthenticated annotations. The auxiliary viewer lens can be checked for runtime and bound core only.

For automation that needs the four distinct process exit codes, invoke the Python entry point directly. GNU Make returns its own failure code.

```sh
python3 -B scripts/ops/verifyInvoice.py --statement invoice.json --chain 31337 --vault "$VAULT" \
  --deployment-block "$CREATION_HEIGHT" --deployment-hash "$CREATION_HASH" --as-of-hash "$OBSERVATION_HASH"
```

| Exit | Status | Interpretation |
|---:|---|---|
| 0 | `verified` | All supported invoice fields match under the reported assumptions. |
| 1 | `mismatch` | Malformed statement, wrong selected identity/anchor or differences from chain evidence. |
| 2 | `incomplete` | Missing or inconsistent evidence, unresolved qualification, archive error, work limit, changing canonical history or ambiguous transfers. |
| 3 | `unsupported` | Unrecognized schema/build/runtime or a deployment, funding history or file/window size outside v1 support. |

Admission checks stop at the first blocking condition, beginning with file parsing and supported schema/build, then selected chain/vault and block pins. For an admitted statement, missing evidence takes precedence over a comparison result. A failed final canonical recheck therefore returns `incomplete` even when the report already contains field differences. A verified result is as of the named block. The verifier requires an externally chosen confirmation/finality policy for uses that need one.

**Historical requirements.** Keep the creation parent and every block through the observation, including transaction lists, receipts, logs, code, storage and historical calls. State queries use EIP-1898 block hashes with `requireCanonical`. Product and selected pool logs are fetched in eight-block ranges and cross-checked against every receipt. The mock tokens emit no transfer events. Movement verification requires single-transaction movement blocks, direct product calls or the supported v2 Safe route, signed product legs and both sides' balance changes. Vault and escrow custody are also checked at every block. Transaction-internal offsetting transfers cannot be individually proven from block-end balances. Missing evidence for a qualification transition or movement yields `incomplete`.

**Export selection.** The operator emits `unison.c1.statement.v1` for a funded ordinary-wallet deployment. Existing files and the browser demo retain that format. It selects `unison.c1.statement.v2` for the supported Safe path or a cancelled unfunded agreement. For a completed local operator manifest and its still-running private IPC chain:

```sh
make -s statement MANIFEST="$MANIFEST" IPC="$IPC" > invoice.json
UNISON_INVOICE_RPC="$IPC" make -s verify-invoice STATEMENT=invoice.json CHAIN=31337 VAULT="$VAULT" \
  DEPLOYMENT_BLOCK="$CREATION_HEIGHT" DEPLOYMENT_HASH="$CREATION_HASH" AS_OF_HASH="$OBSERVATION_HASH"
```

Obtain `CREATION_HEIGHT` and `CREATION_HASH` from your trusted creation receipt. The manifest's later setup anchor serves a different purpose. In v2, `coverage.deployment` and `coverage.asOf` always identify headers. `coverage.fundedAnchor` is the funding header or JSON null for an unfunded cancellation. `creation` carries `kind`, `transactionHash`, `creator`, `vault` and `initCodeHash`. For `safe-create` it also contains `safe`, `singleton`, `helper`, `safeTxHash`, `creationLogIndex` and `executionLogIndex`. These are claims to compare with the selected chain. The verifier locates the creation transaction from the vault's first canonical terms publication.

**Nested creation proof.** The reader requires the pinned SafeProxy, SafeL2 and CreateCall runtimes, the parent-block singleton slot, zero guard, a two-of-three EOA signature check and a single zero-value execution with zero reimbursement. It checks the signed digest, Safe nonce advance, exact `performCreate(0, initCode)` delegatecall, the proxy-emitted creation event and the matching `ExecutionSuccess`. The proxy's parent-block **account** nonce independently yields the new vault address. The verifier checks actual runtime, constructor arguments, immutable parties, bindings and terms revisions before admitting the invoice. The reviewed helper performs one CREATE with those exact bytes, so this path needs no creation call trace. Its historical account-nonce lookup also requires EIP-1898. Multi-operation packages, custom guard execution and ambiguous shared-block Safe or movement attribution are outside supported coverage.

**Unfunded custody.** A cancelled unfunded statement has zero funded principal, credited budget, service and compensation rights. Each token's `custodyAtAsOf` contains physical balances. Its `outsideProductNet` gives cumulative vault and escrow holdings received outside recorded product movements, including pre-creation balances. A product withdrawal spends those holdings and remains separately visible in movements. The verifier checks custody at every covered block, permits isolated net inflows and rejects unexplained debits or ambiguous shared-block changes. This measures balances without identifying a donor. `derived.escrowB` reports physical token1 held, including uncredited balances. `funded`, `reserved`, `claimable` and `refundable` measure contractual rights.

For v2, a mined direct manager `claim()` failure requires a matching canonical reverted receipt and the read-only top-level call trace for the supported transfer error. The verifier checks the scan for omitted claims even when the producer has no action journal. Missing trace history or an unresolved failure gives incomplete verification. Other reverted calls and offchain attempts have limited coverage. Run `python3 -B -u scripts/ops/checkInvoiceCoverage.py` for the owned-chain Safe rehearsal and `python3 -B -u scripts/ops/checkInvoice.py` for compatibility. [Coverage evidence](DEVELOPMENT-EVIDENCE.md#safe-and-unfunded-statement-coverage)

Files and individual RPC responses are limited to 2 MiB. Other limits include 128 blocks, eight transactions per block, 256 logs per receipt, 1,024 product logs, 2,048 product-plus-core logs, 6,000 RPC calls, a 180-second request budget and ten-second transport timeouts. A claimed journal failure also requires a matching reverted receipt and a historical call trace. Logs alone cannot enumerate reverted attempts, and unsubmitted or dropped attempts have no receipt. A provider can serve mutually consistent false or incomplete records. Choosing a second URL does not establish independent operators or a consensus proof. [Execution evidence](DEVELOPMENT-EVIDENCE.md#independent-invoice-verification)

## Matched local wallet acceptance and costs

Run `make check-combined` from the prepared checkout with the pinned Foundry tools, Python dependencies, compiled root/fixture artifacts and prepared Safe release. It starts two disposable Anvil nodes on private IPC sockets. The output gives the evidence directory, preview and invoice block hashes, historical read counts, gas by phase, per-agreement gas by payer, transaction counts and additional owner signatures. Each run gets its own directory under `.local/verification/combined-*/`. Each arm keeps its manifest, previews, both invoices, verification reports and a `gas.json` row per mined transaction. Keep that directory local.

The Safe owns its vault through threshold CREATE. The ordinary wallet owns its vault through direct CREATE. Both use the same service schedule, bounded manager add and external order. The two invoice observations follow principal recovery and refund, then restored payment. The driver selects statement v2 explicitly for the funded ordinary wallet so both reports cover the direct failed claim using its trace. To interpret a run, compare relative service times and economic results across arms, and use each arm’s own block hash for historical reads. [Measurement and browser handoff](DEVELOPMENT-EVIDENCE.md#matched-wallet-acceptance-and-costs)

## Public configuration and signer selection

Use network config under `config/` or an ignored reviewed copy under `.local/ops/`. Set `UNISON_RPC_URL` privately for a credential-bearing provider. Leave shell tracing off. Forge receives the `unison_script` alias. The wrapper verifies the configured chain, pinned block hash, deployed PoolManager code identity and external storage read. The Solidity entry point independently pins the official public core and expected runtime. The fork pins and runtime settings are in [the network evidence](NETWORK-CHECKS.md). The canonical contracts and chain IDs were checked against the [Uniswap v4 deployments](https://developers.uniswap.org/docs/protocols/v4/deployments) and [Unichain network information](https://developers.uniswap.org/docs/unichain/technical-information/network-information).

Supply distinct `UNISON_TREASURY` and `UNISON_MANAGER` public addresses and a unique `RUN_ID`. Production JSON must also specify matching `treasury` and `manager`. For the encrypted-account Forge submission route, set `ACCOUNT` to one Foundry encrypted keystore name. The wrapper derives its public address and compares it to the selected signer before submission. Use an interactive terminal for wallet unlocking. Simulation uses the public sender address alone. Private keys and passwords do not belong in arguments, configs, journals or Git.

The checked-in mainnet config lacks production asset and reference inputs. For a reviewed pair, add the following fields to a private copy of config/mainnet.json.

| Field | Required evidence or value |
|---|---|
| `fixtureAssets` | false for external dependencies |
| `treasury`, `manager` | Reviewed fixed recipient and signer addresses |
| `token0`, `token1` | Ascending ERC-20 addresses, both six decimals, exact debit/receipt, non-rebasing, compatible approval and transfer behavior |
| `adapter`, `source` | Reviewed contracts. Adapter returns the C1 observation for token1 units per token0, with a positive eight-decimal answer |
| `token0Hash`, `token1Hash`, `adapterHash`, `sourceHash` | Expected keccak256 values of deployed runtime code, independently obtained during dependency review |
| `initialSqrtPriceX96` | Explicit reviewed launch price as an integer or decimal string. Its tick must be inside the outward-rounded reference band |

Review token behavior, upgrade controls and proxy implementation identities where applicable. Runtime hashes authenticate the observed code at each supplied address. A proxy runtime hash alone cannot establish its current implementation, future transferability or the economic suitability of a feed. The scripts check order, code, observable scales, quote direction/source, completeness, age at most 60 chain seconds, representability, seed price, liquidity and gross input feasibility. Funding and activation repeat their onchain checks. The deployment script initializes the new pool at the supplied price. Include that transaction in the price review.

For the following current-head commands, export the intended public addresses, run ID, network, config and fresh manifest. The pinned OP Stack Forge runtime can check the sender's native gas balance even while running a read-only script. A direct mainnet-head attempt with an unfunded disposable address stopped at that check. The owned-fork rehearsals use locally funded actors. Use the corresponding network's reviewed sender for a live-head simulation.

```sh
make foundry-preflight-sepolia CONFIG=config/sepolia.json
make foundry-simulate-sepolia CONFIG=config/sepolia.json MANIFEST=.local/ops/sep-preview.json
make foundry-preflight-mainnet CONFIG=.local/ops/reviewed-mainnet.json
make foundry-simulate-mainnet CONFIG=.local/ops/reviewed-mainnet.json MANIFEST=.local/ops/main-preview.json
```

Future public commands require separate authorization, the matching funded account, reviewed configuration, fresh manifest and explicit chain confirmation. They were not executed.

```sh
make foundry-broadcast-sepolia CONFIG=.local/ops/reviewed-sepolia.json MANIFEST=.local/ops/sep-live.json ACCOUNT="$TREASURY_ACCOUNT" CONFIRM_CHAIN=1301
make foundry-broadcast-mainnet CONFIG=.local/ops/reviewed-mainnet.json MANIFEST=.local/ops/main-live.json ACCOUNT="$TREASURY_ACCOUNT" CONFIRM_CHAIN=130
```

## Chain 1301 mock seed release plan

From a prepared checkout, use the [Sepolia session configuration](LOCAL-VIEWER.md#separate-computers-on-unichain-sepolia) with the disposable treasury EOA as direct creator and immutable publisher, an independent manager and a fresh private manifest. Preserve the selected run ID across reviews of the same plan. For this direct Forge route, simulation, submission and mined-seed reconstruction use standard RPC reads, exact transaction input, canonical receipts, compiled code, CREATE/CREATE2 derivation and contract bindings. Both sampled providers passed the historical core reads. Trace availability matters separately when reconciling browser actions or verifying an invoice. [Trace capabilities by operation](LOCAL-VIEWER.md#sepolia-trace-capabilities)

| Seed signer nonce in the reviewed plan | Transaction | Check |
| --- | --- | --- |
| 1, 2 | Direct CREATE of two DemoTokens | Each issues 10,000 tokens to the treasury, six decimals. Ascending contract addresses determine A and B. |
| 3, 4 | Direct CREATE of DemoReference, then HookInstaller | The publisher is the treasury. Manual parity is 1 B per A with an eight-decimal answer and a 60-second maximum age. |
| 5, 6 | Direct CREATE of AgreementVault, then CompensationEscrow | Vault creation also creates OpeningQuote. Verify the treasury/manager and both recipients. The installer creates only the hook. |
| 7 | Install ServiceHook by CREATE2 | Recompute factory, salt and init-code hash. Low 14 address bits must equal `0x0840` for before-add-liquidity and after-swap. |
| 8, 9 | Bind actual hook and escrow through revision 2, then initialize the pinned PoolManager | The resulting draft has no consents, funding or active position. Fee 3,000 pips, tick spacing 60, opening square-root price 2⁹⁶. |

The selected seed signer is the treasury in MetaMask, using the single-approval page below. Only that wallet pays for these nine zero-value transactions. After deployment, separately authorized wallet actions fund 2,000 A and 2,000 B of principal plus 100 B in escrow. The manager needs its own test ETH for consent and later actions. An existing plain 2-of-3 Safe would create a separate vault through the tested threshold CreateCall route with an executor. No Safe was specified for this seed. No new Safe infrastructure is required. The manual reference is refreshed by its publisher before activation. Principal recovery remains independent of reference freshness.

Price the exact simulation before requesting authorization:

```sh
make foundry-preflight-sepolia
make foundry-simulate-sepolia
python3 -B scripts/ops/quoteSepoliaSeed.py "$MANIFEST"
```

The quote reads the sibling Forge dry-run JSON. It sums the nine simulated gas limits and samples the node's suggested priority fee. It queries the OP GasPriceOracle at a single identified block with each unsigned EIP-1559 transaction and the assumed fee cap of twice the base fee plus the tip. An unavailable operator estimate is shown as null. The total covers the seed only. Later approvals, lifecycle transactions, Safe execution, retries, changing fees and offchain services require separate budgets. See [the dated preparation record](../PLAN.md#sepolia-seed-deployment-preparation) for the measured amounts.

Before authorizing a release, reconcile existing manifests and known sender receipts, verify current and pending sender nonces, inspect code and account nonces at the predicted addresses, confirm the historical core and current bindings, and verify signing control privately. Reprice using the agreed roles and run ID. Share the ordered transaction digest and cost scope with the signer. If a send is interrupted, retain the original manifest, Forge journal and hashes. Compare every nonce, inclusion, receipt, created address and installed binding against the plan. Any pending or ambiguous outcome blocks another send. Obtain a new review for changed calldata, nonce or costs outside the authorized budget. [Partial-send procedure](#records-partial-sends-and-verification)

### Manual MetaMask seed approvals

From this prepared checkout on the machine running MetaMask, start the page with the retained simulation and unsigned plan in `.local/ops/sepolia-release-plan-y6fYXW/`. The launcher uses the installed viewer dependencies and compiled contract artifacts. It reads the configured Sepolia endpoint on the server. The seed page serves its own bundled script on loopback.

```sh
cd /home/abdraufdele/Unison
python3 -B -u scripts/ops/seedBrowser.py
```

1. Open **http://127.0.0.1:8769/** in your MetaMask profile. Select Unichain Sepolia (1301) and treasury `0x8e1ab2E805Ef3CC7941Ee9009a9461e5FB039b25`. Click **Connect MetaMask**, then **Review or reconcile**. Connection requests account access only.
2. For the first approval, check **Deploy compensation token B**, nonce **1**, **0 ETH**, gas limit **640381** and predicted contract `0x67Ef88E30A8713b56b2357500d2a350dA4f03912`. MetaMask may show “Contract deployment” with an empty recipient. The predicted address is created by the transaction. Compare the fee estimate and gas settings on screen. Click **Request MetaMask approval** and confirm this one transaction in the extension if it matches. Reject a changed request.
3. Click **Review or reconcile** after inclusion. Repeat for each reviewed nonce. The page checks the plan digest, canonical block, current and pending nonce, occupied addresses, wallet view, effects and actual fees. Each request reprices all remaining rows, including L1 data and operator fees. The limit is 0.001 test ETH in paid plus estimated remaining fees. L1 fees can change at inclusion.
4. After a rejected prompt, review again to begin a new attempt. After a lost response, reload or restart the same command and use **Review or reconcile**. Keep `metamask-progress.json` in the original run directory. A missing hash is recovered from the treasury nonce and canonical block. An unseen request, conflicting replacement, reorg, revert, edited envelope or missing fee evidence holds the session for inspection. For a hashless reservation, inspect Activity and outstanding confirmations in the original MetaMask profile. If both are empty for that nonce, close the other seed tabs and reload this page. Connect, select **Review or reconcile**, then **Review abandoned request**. The preview checks the original reservation, canonical receipts, address occupancy and mined/pending nonces. After checking the wallet, type the exact displayed phrase (for example `RETIRE 4`) only if you accept that the earlier request could still arrive. Confirmation repeats the checks and records the original attempt, observation and acknowledgement in the journal with an unknown outcome. Cancellation preserves the lock. A later wallet hash or inclusion is reconciled against the retained attempts. Select **Review or reconcile** again for a fresh fee and budget review before a separate manual retry.
5. The ninth verified receipt triggers full construction and binding verification and writes `seed-mined.json` beside the original simulation. Ctrl+C stops the listener. Later lifecycle actions require separate authorization.

The focused check runs with `python3 -B -u scripts/ops/checkSeedBrowser.py`. It uses a disposable Anvil, the compiled PoolManager and seed contracts, modeled rollup fees and an injected Chromium test provider. All automated signing stays on its private socket. Actual MetaMask behavior and public inclusion require manual evidence.

## Typed operations

Each invocation checks the mined manifest, endpoint, chain, agreement, current terms and position. For writes, supply `ACTOR`, `RUN_ID`, `TERMS`, `POSITION`, `EXPECTED_STATE` and an absolute `DEADLINE` based on chain time. Accepts and funding commit to the hash onchain. Manager operations additionally commit to position and execution limits onchain. For methods whose ABI has no hash, state or deadline parameter, those checks take place during script simulation. Inclusion can follow another transaction or a state change. Re-read after each receipt and revision.

A local treasury acceptance from a fresh draft can be performed as follows. Review the `read` output and manifest before selecting the parameters.

```sh
export ACTOR="$UNISON_TREASURY" EXPECTED_STATE=0
export TERMS="$(python3 -c 'import json,os;print(json.load(open(os.environ["MANIFEST"]))["termsHash"])')"
export POSITION="0x$(printf '%064d' 0)"
export DEADLINE="$(( $(cast block latest --field timestamp) + 30 ))"
make foundry-action ACTION=accept
make foundry-action-local ACTION=accept
```

Repeat acceptance independently as the manager with a fresh deadline. Once both have accepted, set `ACTOR` to treasury and `EXPECTED_STATE=1`. Invoke `approveFunding` twice with `ARGS='["false"]'` and `ARGS='["true"]'`, then `fund`. After funding use `EXPECTED_STATE=2`. For a demo reference call `refresh` before `preview`, `preflightActivation` and `activate`. Use `make foundry-action` to simulate any operation, `make foundry-action-local` for a single local transaction, and `make foundry-verify` for mined construction and current bindings.

| Solidity file | Individually selectable operations and inputs |
|---|---|
| script/deploy/DeployLocal.s.sol | `preflight()`, `run()` on 31337, local core and C1 deployment |
| script/deploy/DeployUnichainSepolia.s.sol | Same signatures on 1301, canonical core and clearly labeled demo assets or configured external assets |
| script/deploy/DeployUnichainMainnet.s.sol | Same signatures on 130, external pair/reference required |
| script/deploy/VerifyDeployment.s.sol | `run()` reads verified live bindings, terms hash and position |
| script/interact/ReadAgreement.s.sol | `read` returns terms, state, position, qualification and payment. `preview`, `preflightActivation` and `verifySettlement` inspect opening or final recovery. Final return includes any unsolicited escrow surplus |
| script/interact/AgreementActions.s.sol | `revise`, `accept`, `approveFunding(bool)`, `fund`, `activate`, `cancel`. C1 revision supports new reference bindings under fixed economic parameters. Supply `REFERENCE_CONFIG` with `adapter`, `source` and their runtime hashes |
| script/interact/ManagePosition.s.sol | `add(lower,upper,liquidity)`, `remove(liquidity)`, `rerange(lower,upper,liquidity)`. Supply arguments as a JSON array and `BOUNDS_CONFIG` |
| script/interact/SettlementActions.s.sol | `checkpoint`, `claim`, `terminate`, `finalizeExpiry`, `exitLiquidity`, `withdrawIdle`, `refund`. Treasury performs early termination and principal recovery. Anyone allowed by the script may trigger settlement to its fixed recipients |
| script/interact/FixtureOpening.s.sol | `refresh` updates the publisher's parity timestamp only on an explicitly recorded local/Sepolia fixture |

State values are Draft 0, Accepted 1, Funded 2, Cancelled 3, Active 4, Terminated 5 and Expired 6. An active manager order requires the current position ID and an explicit bounds file with `validFrom`, `tickLower`, `tickUpper`, `maxInput0`, `maxInput1`, `minOutput0`, `minOutput1`. The tick bounds constrain the execution tick. The ticks in `ARGS` select the LP range. Quote and review all amounts in token base units. The interval from `validFrom` to `DEADLINE` may span at most 30 seconds. C1 also enforces a 30-second adjustment cooldown.

```sh
make foundry-action ACTION=add ARGS='[-120,120,10000000000]' BOUNDS_CONFIG=.local/ops/order.json
make foundry-action ACTION=remove ARGS='[10000000000]' BOUNDS_CONFIG=.local/ops/order.json
make foundry-action ACTION=rerange ARGS='[-180,120,100000000000]' BOUNDS_CONFIG=.local/ops/order.json
# Future, independently authorized public interaction with the actor's encrypted account
make foundry-action-broadcast NETWORK=sepolia ACTION=accept ACCOUNT="$MANAGER_ACCOUNT" CONFIRM_CHAIN=1301
```

The compiled product selectors, including getters, are inventoried by contract. The same-name typed operations above implement the lifecycle routes and the existing ABI-filtered `make read` covers individual getters, including OpeningQuote, settlementContext and the IC1Token reads. The deployer uses factory installation and PoolManager initialization. PoolManager callbacks, vault-only hook calls, escrow credit and token movement inside custody are protocol-only. DemoToken metadata, balances and allowances are ERC-20 reads. Its ordinary transfers can supply a disposable trader. DemoReference observation and publisher are reads and refresh is fixture-only. [Selector-by-selector map](SELECTORS.md)

## Records, partial sends and verification

`MANIFEST` uses the existing `unison.deployment.v1` schema. The Solidity recipe records simulated constructor inputs and CREATE2 identity. The wrapper adds the git revision/dirty flag, dependency pins, compiler, Forge version, source and runtime fingerprints, recipients, reference source, network and mode. Check `status` first. `simulated` contains predicted addresses and terms, zero receipts and no mined anchor. A completed broadcast reconciles Forge's transaction hashes and payloads with RPC receipts. It reads the anchor, runtime hashes and final terms from the mined chain. The vault creation timestamp can change the terms hash. A fork-rehearsal record belongs to its disposable endpoint.

The wrapper reserves a new filename exclusively and keeps its sibling .forge/ directory for the recipe, Forge output and per-action journals. An interrupted process can leave `building` or `partial`. Preserve both files and the ignored Forge cache. Inspect the sender's pending and mined nonces, all journaled hashes, block inclusion, receipt status, CREATE addresses, factory call, hook flags and installed revision. Compare the recorded calldata with compiled constructors before deciding about any recovery. A simulation or a new filename cannot establish which prior transactions were mined. The supplied commands do not resume or redeploy automatically. Avoid sharing provider URLs, private cache files or wallet data.

For a future real deployment, run `make foundry-verify NETWORK=... CONFIG=... MANIFEST=...` before explorer submission. For each actual constructor entry, use `forge verify-contract --chain "$CHAIN_ID" --watch --constructor-args "$ENCODED_ARGS" "$ADDRESS" "$SOURCE:$NAME"` with those exact fields from the verified manifest and the pinned toolchain. This includes the vault-created OpeningQuote and the factory-created ServiceHook. Public cores and externally supplied dependencies retain their original provenance. Configure the explorer API key privately in the environment. Public transaction submission and explorer verification remain unexecuted.

## Executed script evidence, 27–28 November 2026

All nine .s.sol files in the operations table compiled with Forge 1.8.7 and solc 0.8.26, Cancun, via IR and 200 optimizer runs. The deployment and interaction journals contain 47 mined deployment transactions and 66 mined typed actions. The fixture coordinator recorded 36 additional receipts for setup, external trades and the deliberate local payout failure. The ledger identifies the script, selected operation, signer role, status and transaction hash. All hashes are for disposable chains. The fixture coordinator retained hashes and statuses without block numbers in its summary. [Receipt ledger](FOUNDRY-RECEIPTS.csv)

| Chain and close | Deployment / action receipts | Qualifying seconds | Manager paid B | Treasury refund B | Earned reserve held through refund B | Principal received A / B |
|---|---:|---:|---:|---:|---:|---:|
| Local early termination with recipient fault | 12 / 19 | 113 | 37,666,666 | 62,333,334 | 7,666,666 | 2,001,799,918 / 2,001,810,749 |
| Local expiry | 10 / 14 | 287 | 95,666,666 | 4,333,334 | 91,333,333 | 2,001,799,920 / 2,001,810,751 |
| Separate unfunded local cancellation | 10 / 1 | 0 | 0 | 0 | 0 | 0 / 0 |
| Sepolia fork at 68880930, early termination | 9 / 19 | 111 | 37,000,000 | 63,000,000 | 7,000,000 | 2,001,799,918 / 2,001,810,749 |
| Mainnet fork at 64985000, expiry with external stand-ins | 6 / 13 | 287 | 95,666,666 | 4,333,334 | 91,333,333 | 2,001,799,920 / 2,001,810,751 |

Amounts are six-decimal token base units. The runner checked the payer's nonce, actual mined input and sender, deployed bindings, separate funding balances, manager credits, the treasury's actual withdrawal and refund deltas, and the final zero escrow balance. The receipt review also decoded CompensationClaimed, BudgetRefunded and IdleWithdrawn, checked their emitters and indexed recipients, and matched cumulative amounts to the independent balance results. The four funded cases read terms, qualification, opening preview and activation preflight. VerifyDeployment and the terminal settlement reader returned successfully. The terminal reader checked the retired core position directly.

Both early-close cases exercised acceptance reset after a real reference revision, exact approvals, funding, activation, add, remove, rerange, external swap interruption and recovery, checkpoint, claim, termination, exit, withdrawal and refund. Both expiry cases exercised finalizeExpiry. Wrong deployer, wrong chain, wrong actor, stale terms and position, elapsed deadline, incorrect recorded hook flags, a treasury attempt at a manager action and excess liquidity failed before a signer nonce changed.

The local early-close script rejected a blocked claim during Forge simulation. The fixture coordinator separately mined that same typed claim with receipt status 0 and confirmed the paid balance was unchanged. Treasury received both principal assets while the fault remained active. Refunding left exactly 7,666,666 B base units in escrow. Clearing the fault allowed the subsequent Solidity claim to pay that reserve.

The final interrupted mainnet fork log first reported an upstream eth_chainId ReadTimeout after successful compilation. The corresponding Sepolia retry reported ConnectionError at the same read. Both stopped during fork startup. An earlier mainnet rehearsal reached previewOpening and the vault rejected an aged stand-in observation. The recovered runner advances owned blocks deterministically and exercises the stale observation after settlement. The same-pin retries completed with exit 0 on both official cores. The mainnet production-template negative separately rejected the missing reviewed pair and reference. Supplying fork-local external stand-ins exercised the full production code path. Reversed token order, incorrect code identity and stale reference also failed preflight.

Separate unsent script runs on the pinned forks produced a simulated Sepolia draft and the expected mainnet production-template rejection. Each left zero receipts and an unchanged treasury nonce. The retained loopback Make smoke produced distinct simulated and complete v1 manifests, verified the mined draft, read the token symbol through the legacy reader, and mined one typed acceptance. The legacy operator regression printed its completed block-33 reconciliation, including zero remaining rights. The interrupted local and legacy jobs have retained terminal results and journals where applicable. Their original shell exit codes and temporary smoke source were unavailable on recovery. The focused AgreementLifecycle regression passed 11/11, as did the compiled selector inventory, generated viewer artifact check, formatting and signer-routing checks.

Public broadcasts, public encrypted-wallet signing and explorer submissions remain unexecuted. Mainnet requires a reviewed production pair, adapter, source, roles and launch price. Independent A6 reproduction and customer/economic validation remain open.
