# Local agreement viewer

The viewer reads a single mock C1 agreement at one mined block. It opens in the accepted and fully funded state. The service clock shows the contract's projected entitlement at the displayed block alongside the last persisted checkpoint. Page load, polling and **Refresh reads** leave the chain at the same head. Select **Use this demo run** to operate the named local actors. [M6 comparison and economic limits](M6-COMPARISON.md)

## Connected wallet workspace

From the prepared checkout, run `make viewer-build`, then `make viewer-preview` and open [the wallet workspace](http://127.0.0.1:5173/wallet). The root page still opens the disposable local demo. The wallet workspace uses the injected provider for reads and simulations. It needs an accessible deployed mock agreement, its vault address and the operator’s completed `unison.deployment.v1` JSON file. Select Local Anvil (31337) or Unichain Sepolia (1301), choose the file and open the vault. The file stays in browser memory. A reload requires selecting it again. The demo launcher’s schema-1 manifest serves the separate root view.

The reader checks the deployment block hash, creation transaction and receipt, compiled runtime identities, constructor route, pool and custody bindings, token scale and run identity. Sepolia also requires the pinned header and official PoolManager address and runtime. A Safe treasury requires the supported plain 2-of-3 configuration and pinned proxy, singleton and CreateCall code. The wallet needs RPC access to the relevant historical blocks and state. An account or network change discards the previous review.

Read the displayed block number and hash alongside the terms, consent, funded principal, qualification, projected and persisted service, payment rights and recovery availability. The named treasury and manager can prepare consent. Once both accept, the treasury can review exact vault allowances and funding. The manager stays a direct caller when the treasury is a Safe. A Safe owner prepares a Safe CALL package using the current Safe nonce and a digest checked against the contract. The simulation is of the inner call. **Revalidate and download** repeats the identity, terms, role, allowance, nonce and simulation checks before exporting the unsigned review. The local lifecycle entry below adds explicit signing and submission.

Run `make check-wallet-browser` with the pinned local dependencies and Chromium available (set `CHROMIUM_PATH` if installed elsewhere). The harness starts its own Anvil, Vite preview and Chromium. The test provider exposes only reviewed read methods to the page. The fixture drives independent mined state changes outside the browser. Failed assertions capture the step, visible status, browser errors and a screenshot in ignored `.local/verification/wallet-browser/`. Regenerate the wallet ABI/runtime pins after intentional build changes with `python3 -B scripts/viewer/walletArtifacts.py`.

## Execute a local agreement

Use the prepared checkout with pinned Safe release artifacts, Forge output and the existing mock assets. Create an owner-private directory and keep the node running in its terminal.

```bash
install -d -m 700 .local/wallet-session
make local-node IPC="$PWD/.local/wallet-session/node.ipc"
```

In another terminal, initialize the supported Safe and mock infrastructure once on that same disposable node. The seed includes the fixed principal and compensation tokens for its treasury. An ordinary treasury using the same infrastructure needs its own gas and mock token balances. The controlled browser test prepares each treasury independently.

```bash
export IPC="$PWD/.local/wallet-session/node.ipc"
export MANIFEST="$PWD/.local/wallet-session/seed.json"
export JOURNAL="$PWD/.local/wallet-session/agreement.json"
make safe-draft-local
make wallet-lifecycle
```

Open the address printed by the operator, normally [the local lifecycle workspace](http://127.0.0.1:4174/wallet?lifecycle). Configure the injected wallet for this exact Anvil node on chain 31337. It must support historical reads and `anvil_metadata`. Each participant controls their wallet independently. The adapter serves the built viewer and uses private IPC for reads, simulation and verification. The injected wallet handles signatures and sends. Keep the journal in its private directory and reuse its path to resume. Use a different journal for a different agreement.

**Creation.** Choose the ordinary treasury or the configured plain 2-of-3 Safe and enter the independent manager. Review the fixed terms, pool and token addresses before the first wallet prompt. The ordinary treasury creates the vault directly. The Safe delegates the compiled constructor to the pinned CreateCall helper. The executor creates the escrow, installs the hook and initializes the mock pair. The treasury binds the actual custody addresses before either party accepts. Alternatively, open the configured completed manifest by entering its vault address.

**Participation.** Switch to each party's wallet and review the exact terms hash. A treasury revision before funding clears prior consent. The treasury approves the two exact allowances and funds the vault and escrow in one contract call. Publish the disposable mock observation under **Disposable mock controls** before activation. The manager can then review position changes with explicit tick, token, liquidity and deadline limits.

**Safe execution.** A proposal is shared by participants using the same local journal. Each owner checks the digest and signs independently. A detached JSON record contains `owner`, `safeTxHash` and `signature`. The adapter recovers two distinct current owners and checks the threshold, nonce, typed digest and signed-call simulation before the executor submits. The browser checks the returned outer calldata against the reviewed fields and signatures. Funding uses the tested bounded Safe gas mode. A mined outer receipt can report an inner failure and consume the Safe nonce.

**Interruption and recovery.** The adapter persists the exact sender, nonce and calldata before the wallet prompt. Reload or reconnect and use **Refresh chain and journal**. A changed transaction at the same nonce is marked replaced. A mined result requires canonical inclusion and product effect checks. Ambiguous submissions remain locked. If the wallet gave no hash, the bounded search covers 256 blocks. Preserve the journal for manual reconciliation if attribution remains uncertain. Terminal liquidity exit and idle withdrawal are separate from manager payment and refund. The statement records earned and unpaid compensation alongside unearned refundable budget.

Export the manifest for the wallet reader, the isolated-position preview or the v2 statement. For a statement, obtain the creation block and hash independently, then use the invoice verifier with a trusted archive provider. Exports retain the statement producer's bounded history window. Run `make check-wallet-lifecycle` to exercise controlled injected wallets on two new disposable chains. The existing `make demo` and `make check-wallet-browser` remain the demo and review-only entry points.

### Separate computers on Unichain Sepolia

The hosted route serves one agreement at one HTTPS origin. Each participant opens its URL in a normal browser, signs in with their assigned site login and connects the matching wallet. The browser handles wallet selection, signatures, submission and independent contract reads. The keyless coordinator shares Safe signatures and a durable pending-intent journal across devices. It uses HTTPS archive RPC and exposes only named C1 actions. The reverse proxy authenticates requests. A private Unix socket between proxy and coordinator carries HTTP. Each agreement needs its own origin, socket, journal and participant login file.

**Prepare the infrastructure.** Use the pinned Sepolia configuration and the existing Foundry demo-assets route. Its two six-decimal DemoTokens have fixed initial inventory. Its DemoReference fixes a manual 1 B per A quote and binds its publisher to the deploying wallet. Obtain disposable test gas separately. The deploying wallet distributes mock inventory to the intended treasury or Safe before funding. Agree on the initial treasury/publisher and an independent manager. For Safe creation, independently verify the existing plain 2-of-3 SafeL2 v1.4.1 proxy, three EOA owners and a separate gas-paying executor. Use the pinned singleton, proxy factory and CreateCall release.

From the repository root on a prepared checkout, the next deployment-preparation step is a simulation with those agreed **public** addresses. Set `UNISON_TREASURY` and `UNISON_MANAGER` to those addresses first. A fresh private directory avoids overwriting evidence.

```bash
umask 077
install -d -m 700 .local/ops
SESSION=$(mktemp -d "$PWD/.local/ops/sepolia-wallet-XXXXXX")
export CONFIG="$PWD/config/sepolia.json" MANIFEST="$SESSION/simulation.json"
export RUN_ID="0x$(openssl rand -hex 32)"
make foundry-preflight-sepolia foundry-simulate-sepolia
```

Simulation does not supply a mined manifest. Starting a real session requires an independently authenticated completed deployment from a separately authorized testnet release. Check its vault and anchor hash against canonical chain data. The coordinator accepts the Forge mock seed or a completed Sepolia browser agreement. It rejects fork/simulation records, fault tokens, foreign cores and unrecognized creation routes. Set `MANIFEST` to that mined record, `VAULT` to its seed vault and `ANCHOR_HASH` to its 0x-prefixed deployment anchor. Set `UNISON_RPC_URL` on the coordinator host if the default read endpoint lacks archival state or complete `trace_transaction` support. The browser needs an independently configured Sepolia wallet RPC capable of historical reads. Keep private endpoints out of browser builds and shared files.

#### Sepolia trace capabilities

| Operation | Required evidence |
| --- | --- |
| Nine-transaction direct Forge seed | Standard RPC for simulation, submission, canonical receipts, exact inputs, code and contract state. The seed reconstruction path uses neither trace method. |
| Successful browser direct consent and direct DemoToken approval or revocation | Match the exact canonical call, receipt event and historical state. Allowance reconciliation also checks the compiled token runtime, reviewed spender and amount, and the full expected custody change. These paths need no sibling trace. Run `python3 -B scripts/ops/checkSepoliaWallet.py --allowances-only` for the A/B fork regression. |
| Successful direct funding, manual reference refresh and activation of the configured mock deployment | Funding requires the exact three token transfers, vault funding and escrow credit events, and custody reconciliation. The reference emits no event. Its pinned implementation, publisher, exact refresh call and timestamped observation establish publication. Activation requires both seed transfers, the core's position event, vault and hook events, and the historical position, accounting and qualification checks. Run `python3 -B scripts/ops/checkSepoliaWallet.py --opening-only`. |
| Other browser lifecycle actions and invoice custody or Safe nonce attribution | Check canonical inclusion. If the block contains siblings, the existing verifier needs complete `trace_transaction` call trees for those siblings, bound to their transaction and block hashes. Missing or overlapping evidence keeps the outcome incomplete and a pending submission locked. |
| Invoice explanation of a mined direct manager claim failure or a supported journaled revocation failure | `debug_traceTransaction` with top-level `callTracer` supplies the exact historical revert data. A reverted receipt establishes failure on its own. The specific explanation requires the trace. |

For a case needing traces, select a provider that confirms the relevant method **and historical coverage on chain 1301**. Configure `UNISON_RPC_URL` privately on the coordinator, or `UNISON_INVOICE_RPC` for independent invoice verification. Keep the same chain, canonical anchors and pending journal. A top-level debug trace omits the nested calls needed for sibling attribution. The current verifier has no alternate sibling trace format. Run `python3 -B scripts/ops/checkWalletArchive.py` once after changing provider access to profile its capabilities. Exit 2 reports an unavailable sample capability. A passing sample does not establish completeness for another transaction.

**Start the HTTPS session.** Provision DNS, a trusted certificate and a reverse proxy for the dedicated hostname. Give the coordinator user and proxy worker a shared private Unix group. Create a setgid runtime directory (mode 2750, owned by the coordinator and shared group) at `/run/unison/session`. The coordinator creates its socket with mode 0660. Keep the journal on persistent storage private to its service account. Install the example in Nginx’s HTTP context, substituting the session hostname and certificate, key, socket and password-file paths. One backend process holds the exclusive journal lock. [Tested Nginx template](../config/hosting/sepolia.nginx.conf)

Create the Basic-auth file with one login per participating EOA, using the full address as the username. For example, `htpasswd -B -c /etc/unison/session/participants.htpasswd "$FIRST_ADDRESS"` creates a **new** file. Use `htpasswd -B /etc/unison/session/participants.htpasswd "$NEXT_ADDRESS"` for each subsequent login. Supply unique site passwords privately through the interactive prompts. Enroll the ordinary treasury or the three Safe owners and executor, the independent manager and the reference publisher. The proxy overwrites the identity header, strips the password header, and forwards to the protected socket. The coordinator checks login identity against the claimed actor, exact Host and Origin, configured parties, chain and deployment.

Set `ORIGIN` to the exact HTTPS origin, `TREASURY` to the intended EOA or Safe and `MANAGER` to the independent manager. The organizer supplies the verified seed vault and anchor separately from the manifest. For a Safe append `--safe "$TREASURY" --executor "$EXECUTOR"` to the final command.

```bash
make viewer-build
python3 -B -u scripts/ops/walletOperator.py --sepolia --manifest "$MANIFEST" \
  --vault "$VAULT" --anchor-hash "$ANCHOR_HASH" --journal "$SESSION/agreement.json" \
  --proxy-socket /run/unison/session/coordinator.sock --origin "$ORIGIN" \
  --treasury "$TREASURY" --manager "$MANAGER"
```

Validate the site configuration with `nginx -t` before enabling it through the host's service manager. The root redirects to the seed-pinned wallet URL. Share that URL and compare the seed identity independently. **Create** uses the verified seed pair for a fresh agreement. **Open** loads the configured completed deployment when its parties match this run. After creation, share its manifest, actual vault address and creation receipt. A separate browser can inspect the file in agreement lookup. All submitting participants use the original journal, including after reload. Restore the same journal, roles, origin and seed to resume. Back up the state and retain unresolved transaction evidence.

For developer rehearsal, omitting the four hosted flags starts the loopback listener. An SSH forward can reach that listener. Hosted participants use the authenticated HTTPS route above.

**Operate the agreement.** The ordinary treasury creates the vault directly. For a Safe, two owners authorize the vault CREATE through the official helper, and the executor submits. Complete the escrow, hook, binding and pool initialization stages. Check the actual treasury, manager, revision and terms hash. Both parties accept independently. A revision invalidates previous consent. Approve exactly 2,000 A and 2,100 B. The single funding call delivers 2,000 of each to principal custody and 100 B to the separate escrow. The pool fee is 3,000 pips and spacing is 60. Activation starts a 300-second period. Manager adjustments have a 30-second cooldown and a maximum 30-second execution window. All times come from chain headers.

**Opening observation.** Only the adapter's immutable publisher sees the manual refresh action when funded. That wallet signs `DemoReference.refresh()`. The contract timestamps its fixed parity observation at inclusion. Publish when the treasury and owners are ready. The vault enforces pair, scale, price, freshness and activation cutoff at execution. If the observation expires after 60 seconds or changes during collection, refresh, prepare and inspect activation again. Detached Safe signatures can only be imported against a matching transaction digest, current owners and nonce. The fixed quote carries no market-price assurance. Exit, withdrawal, claim and refund have their own contract permissions and do not need a fresh quote.

Terminate or finalize expiry, then exit liquidity and withdraw idle principal. Claim earned B and refund unused B separately. Export the deployment and v2 statement. Verify with the existing `make verify-invoice` command, a separately selected archive RPC and trusted creation block, vault and as-of hash. The public v2 scan covers up to 4,096 consecutive blocks, 64 transactions in one block and 1,024 product events; missing history, conflicting sibling traces or exhausted verifier budgets can leave it incomplete. Capture evidence promptly. A lost wallet response locks the submitted intent. Refresh the original journal for canonical sender/nonce reconciliation. For an unresolved receipt retain the journal and hash. Successful outer Safe inclusion alone does not establish the product outcome.

Stop the coordinator with Ctrl-C or the host service manager. Keep the journal for restarts. The existing co-located Anvil route below continues to use its private socket and fixture controls.

**Reproduce the HTTPS check without broadcasting.** On the prepared development checkout, install Nginx and OpenSSL and select the compatible Chromium executable with `CHROMIUM_PATH` if needed. Set `NGINX` to the Nginx executable if it is outside PATH. Run these commands separately and serially from the repository root so upstream fork failures can be distinguished from browser failures.

```bash
make viewer-build
python3 -B -u scripts/ops/checkSepoliaWallet.py --browser --safe
python3 -B -u scripts/ops/checkSepoliaWallet.py --browser
```

Each check starts a disposable pinned fork, a temporary TLS proxy with independent participant passwords, and separate Chromium profiles. It checks cross-origin and forged-identity rejection before creating the agreement. The fixture alone controls test wallets and time. The browser exports its manifest, preview and statement, reopens the manifest in another profile, and hands the statement to the independent invoice verifier. Testing the hosted route this way does not establish Internet hosting, support for a particular extension, or acceptance by independent participants.

Both commands exited 0 in the 2 December 2026 rehearsal. The ordinary wallet completed rerange and termination. The Safe completed threshold execution and expiry finalization. Both recovered principal, refunded unused B, claimed earned B and independently verified the final export. On the ordinary-wallet run the activation simulation took 28.888 seconds. Wait for the review and compare the current observation before signing. If the reference expires, the publisher must refresh it and the treasury must review activation again.

### Participant session setup

The original Safe draft uses fixture owners and an Anvil executor. For a co-located rehearsal, supply six disposable public wallet addresses and prepare a new participant Safe from the verified seed. The factory transaction binds the owner initializer, both other treasury-side roles and manager to that seed run. The operator verifies this receipt before opening the participant journal. The facilitator and participant commands, signature exchange steps, verifier inputs and private checklist are in the [participant rehearsal guide](PARTICIPANT-REHEARSAL.md).

### Operator trust boundary and hosting prerequisites

The operator trusts the local OS account, its private IPC socket and journal, and the built viewer served from its loopback address. HTTP mutations require the exact listener Host, matching browser Origin and a bounded JSON command with recognized fields. A request after the initial status read carries the observed instance, deployment and agreement context. The actor address selects the review role. Authority to move assets comes from the injected wallet or two recovered Safe-owner signatures. Local programs running as the user can construct HTTP headers and access that user’s files. Keep collected owner signatures private until execution.

The adapter’s IPC transport admits historical reads, tracing, gas estimation and simulation. It rejects signing, submission and node mutation, including in RPC batches. The server derives targets and calldata from compiled named actions, verified bindings, current terms and fixed custody recipients. The browser receives selected public deployment fields and canonical receipts. The API never needs a signer account, wallet key or credential-bearing RPC URL. Use one journal per agreement under a single operator. The submission lock is local to that journal. An unanswered wallet prompt with no attributable transaction requires manual reconciliation. A receipt with ambiguous sibling effects also stays unresolved.

The hosted Sepolia route uses an authenticated TLS proxy, one admitted group per origin, a protected backend socket, bounded requests and a durable per-agreement journal. Review the host, TLS, access provisioning and backup configuration before a real session. Public deployment, extension compatibility and independent human acceptance require their own evidence.

Run `python3 -B -u scripts/ops/checkWalletLifecycle.py --attribution-only` to check receipt reconciliation. For successful direct consent, the coordinator matches the canonical call and the vault's transaction-specific `PartyAccepted` event, then checks the party's accepted revision and terms hash at inclusion. The fixture verifies that a missing event keeps the request locked and that complete consent evidence resolves it even when sibling traces are unavailable. A separate cancellation with ambiguous block-end effects stays locked across restart and retry.

## Start, inspect and stop

Restore the active root Git submodules before building. This is separate from replaying the preserved historical M1 experiment.

```bash
git submodule update --init -- lib/v4-core lib/solmate lib/forge-std lib/openzeppelin-contracts
make prerequisites
```

[Dependency layout and pins](DEPENDENCIES.md). If replaying a historical detached revision, use that revision's own README setup; older revisions used the experiment vendor tree.

Use the toolchain and implementation pin in [README setup](../README.md#setup). Once the pinned protocol sources and Python packages are present, build the checked artifacts and preview from the root.

```bash
make prerequisites
make viewer-install
make deps sizes artifacts viewer-build
```

Start `make demo` in a foreground terminal and wait for **Ready**. Run `make viewer-preview` in a second terminal at the same root and open `http://127.0.0.1:5173/` using that exact host. The presentation uses the built preview. The earlier dependency assessment records the scope of its installed-tree checks. [Viewer dependency assessment](VIEWER-DEPENDENCIES.md)

The launcher reserves port 18547 before starting its own loopback-only Anvil with a private IPC socket and fresh disposable accounts. The runtime manifest is public-safe JSON held in memory at `http://127.0.0.1:18547/deployment.json`. It can be inspected with `curl -fsS http://127.0.0.1:18547/deployment.json`. An occupied port causes startup to fail. Leave its existing owner alone or use the already running viewer deliberately after checking the manifest and run ID.

Enter these commands **at the fixture prompt**. Local chain time advances only through the explicit setup actions in this fixture.

| Command | Effect |
| --- | --- |
| `inspect` | Independently read lifecycle, actual core position, balances, qualification and compensation with Web3.py. Quantities are raw base units. |
| `activate` | Treasury activates the funded agreement at chain time 2000. Mine one block at 2001 to expose six-decimal rounding. |
| `interrupt` | After activation the trader offers 700 B for A, limited at tick 120, at chain time 2090. |
| `terminate` | After activation treasury stops the period at 2180. Earned reserves and final unearned funds remain in escrow for inspection. |
| `reset <full-current-run-id>` | Verify the current endpoint, chain, anchor and onchain agreement ID. Close only the launcher's own child, then build a new funded deployment with a new identity. Copy the ID from this prompt or manifest. |
| `stop` | Shut down the read endpoint and its owned Anvil. Ctrl-C also closes this foreground launcher. Use Ctrl-C in the second terminal to stop Vite. |

Allow one refresh interval (eight seconds) after a command or select **Refresh reads**. A fresh run can have the same chain ID and block height as its predecessor. The launcher uses the vault's immutable random agreement ID as the onchain run marker. The manifest binds the loopback read endpoint, chain ID, marker, funded block number/hash, deployment addresses, runtime code hashes and a SHA-256 identity over the named compiled creation bytecodes. The vault's bytecode includes its constructor-created opening helper. The artifact loader checks source hashes and compiler settings. Export new read bindings deliberately with `python3 -B scripts/viewer/artifacts.py` after an intentional artifact change. [ABI exporter](../scripts/viewer/artifacts.py)

The browser accepts only this build and endpoint. It verifies the funded block anchor, code, vault marker, terms bindings and recipients, pins financial/core calls to the same block and rechecks that block hash. Changing the manifest clears the previous snapshot. Read failures mark retained same-run data stale. Identity or missing-code failures clear the financial display. The local gateway exposes four read RPC methods. Fixture transactions and time controls use the launcher's owned IPC connection. The control session uses an origin-bound, run-specific anti-CSRF token. Signers stay in the disposable Anvil. [Reader](../viewer/src/read.ts) · [Fixture launcher](../scripts/viewer/demo.py)

## Run the payment-failure journey

Open the agreement, verify its run ID under **Pool and deployment**, then select **Use this demo run**. Starting with the funded agreement, select each action in the payment column below in order. The launcher submits one fixed transaction per click. Follow the pending actor and action, then expand its mined receipt for the transaction hash, sender, target, block, time, result and reconciled balances. The service clock and custody panel refresh from the chain. An interrupted request can have an uncertain outcome. Refresh reads and inspect the latest receipt before proceeding.

The table records one Chromium author replay on 25 November 2026. The payment run was `0xe8bce929dc235adc9ca4a5e5599c06c3f554c86d9c01a318e829cfa11fef6344` on local chain 31337. Each hash identifies a local transaction in that run. Deployments generate fresh accounts, hashes and agreement IDs.

| Block | Chain seconds | Payment journey and observed result | Transaction hash |
| ---: | ---: | --- | --- |
| 23 | 2000 | Treasury activated. Block 24 was an explicit empty observation at +1 s. | `0x7e40368bb7c2a46ed2ebc5d911bad06e819f64440346af44926316780757f8ca` |
| 25 | 2120 | Trader offered 700 A toward tick −20. The position still qualified at Q=120. | `0x689a39207e46ebf19b13e27d79eb6a9533eae7c15948c7ebac1fe75f5509be63` |
| 26 | 2120 | Manager received 40 B. | `0xa36059dc9bea969cd363d8973e793c1ea86ec0f21383d7d8b1468807214764c7` |
| 27 | 2180 | Treasury checkpointed Q=180. Escrow showed 60 B earned, 40 B paid and 20 B reserved. | `0x3797cf62e4b1d7eac6f066dc419241038b8a38b2ff4deea40f5d891f381d3012` |
| 28 | 2180 | Mock operator blocked only transfers of B from escrow to the fixed manager. | `0x03a4ba95cacf0e91b3c4f1293f1632bc610a6d4db2224ca3a97e5a1de763b468` |
| 29 | 2180 | **Reverted.** The 20 B claim reached the blocked token transfer. | `0xe20d347170c71b68521fb09f9f87f90b25d3327afe54363ff567e20e4e1c9a8f` |
| 30 | 2180 | Treasury terminated. Q froze at 180. Escrow held 60 B, of which 40 B became refundable. | `0x6cfaa316dd3924582a2c93849d503c7c5926583fb0f01d791ffa5006b03072d6` |
| 31 | 2181 | **Reverted.** The manager tried to remove one quarter of the position after authority ended. | `0x75492086dcaaf48e39310d9ff8b91c511ee14bd69cefe671bc1f872e519f34fb` |
| 32 | 2182 | Treasury removed all liquidity. Core returned 698.218788 A and 498.228754 B principal plus 0.301038 A in LP fees to the vault. | `0x649d044e6d2a92611517b13d7bd15a1de052c59994d895df67c51e4045805333` |
| 33 | 2183 | Including idle inventory, treasury received 2,100.346049 A and 1,900.054977 B. Vault balances and owned liquidity were zero. | `0x47a4e9753944da6a838a331c601add06c54aedbb6b321a313a3796ff2353a25d` |
| 34 | 2184 | Treasury received the 40 B refund. Escrow retained exactly 20 B. | `0xb0003969a46981418c41241d6ace2f32310fae8efa33958f35abd1fd95f18185` |
| 35 | 2185 | Mock operator restored the manager route. | `0xdf05cf2d82b88b4e8ccacc00b5e127419c0dde77a94e7ae2efe61438fb28cabd` |
| 36 | 2186 | Manager received the preserved 20 B. Final manager receipts totaled 60 B. | `0x33e868e18fa94271636a2c9280ad173eeefc6d383c2bd7ef2e685946741d060d` |
| 37 | 2187 | Repeated manager claim succeeded with zero transferred. | `0xa32e761bb134db7ce41f0430ff955414927b3c360700cc07f5391e9d74e1fb89` |
| 38 | 2188 | Repeated treasury refund succeeded with zero transferred. Escrow held zero. | `0x370888a76f2cfcd031cd11640867bf383a96c5a7d684978e9fb03ce690a407cf` |

Anvil permits the same timestamp across distinct blocks. The Q=120 claim and the Q=180 fault/claim/termination sequence use this feature deliberately. The blocked claim returned `TransferFailed(address)` for the actual B token. Its nested call trace contained the escrow's `transfer(manager, 20000000)` and the mock's `blocked route` error. Before the revoked removal, the controller simulated the identical manager, calldata, live position and bounds at active block 29. It succeeded there and reverted with `InvalidPeriod()` at block 31, inside the same validity window. Both mined failures left the recorded position, entitlement, treasury, manager, vault and escrow token balances unchanged. Transaction gas is outside these mock-token balances. [Worked compensation fixture](COMPENSATION.md)

### Interrupt and recover on a separate run

At the bottom of the page expand **Disposable run management**, enter the full ID of the current run and select **Reset named run**. Wait for the page to show a different funded run ID and select **Use this demo run** again. Activate, choose the alternate interruption action, return to the opening band and close the recovered position. The replay used `0x8915e6311994f8eac80556561ce392859a164c9977f23bf99e866267e7255b7c`. Its funded anchor changed even though both runs reached the same height on chain 31337.

| Block | Action and service observation | Transaction hash |
| ---: | --- | --- |
| 23 | Treasury activated at 2000. | `0x3939b4609afd7d883b20121b69be3fa1ed1e26fc512cdeee05296f2102235da3` |
| 25 | At +90 s the trader offered 700 B toward tick 120. Actual tick 120 was outside the half-open position. Q=90. | `0x75aa56c65590b6645828cff03d166904fd0f6c2374fc571e91e3c31434b8c8d9` |
| 26 | At +210 s the trader offered 700 A toward tick 0. Actual tick −1 qualified again. Q remained 90. | `0x102dea496774c5f0cafba14cdd44ebeef1ad02da79f37372327b6267e8acd1cb` |
| 27 | Treasury terminated at +240 s with Q=120. Independent IPC inspection found 40 B earned and reserved, 60 B refundable, and 100 B in escrow. | `0x6a1945f83bf29900d7ce6f48ae3714612e5565633c63ff14153932b1a68f2b49` |

### Permitted manager rerange on a fresh run

Use an accepted, funded run from the updated launcher. Select **Use this demo run**, activate, then select **Manager journey: checkpoint the seed after 30 s**. Follow the manager, trader and treasury actions below. After withdrawal select **Build statement** and **Download JSON**. To exercise the path while keeping another deployment running, serve the built frontend as above and run the following command.

```bash
timeout 120s python3 -Bu scripts/viewer/check_statement.py manager
```

This command creates a fresh disposable chain, verifies its funded anchor and contracts, drives the actual page in Chromium and closes only its test fixture. Set `CHROMIUM_PATH` to an installed compatible Chromium if needed. The existing payment and interruption paths are separate choices after activation. [Browser journey](../viewer/check-manager.mjs) · [Core and custody checks](../scripts/viewer/check_manager.py)

The manager requests exactly 100,000,000,000 L at [−180, 180). Its width is 360 ticks, both edges align to spacing 60, and each extends the opening band by 60 ticks. C1 allows width 480 and extension 120. Execution requires a stored tick in [0, 1), an inclusive window of [2030, 2040] s, a maximum add input of 900 A and 900 B, and minimum removal principal of 598 A and 598 B. The controller checks the old ID, reads both candidate core keys and simulates the complete call from the named manager against actual parity inventory. It then submits the same calldata at 2031. No token, time, actor or range can be selected in the browser.

The verified run ID was `0x7416c778cee864418d1141605914ffcc16058ad6241bbfdf13a73f80a307f8f9`. The pool was `0xfa42b6fad8a05b808efa84076e1a2bb57fb52c889451eaed5c34c84100143ac7`, the core `0xeA65a3402Cb39E04Da646933985B1c9670d0e23c`, the vault `0xEE1Ec117328B89cB4ba89E5CA28C7Ef30A9b0D15`, and the manager `0x27b5fa6358b7bfa95D5eD5900b71fB2c0C120E7f`. The mined calldata bound terms hash `0x23628b6ca79fdf9a27d29082238ddd56df65bed2962af104ee8e463926023ebc` and the vault seed ID `0x77ee59b1b9a818bb00e2a2e2509a895707880844bb62905bba88c7c3290aa9a8`. The new ID was `0x8fe15812f7e8549f69e645608e08433732fe8f7059cecca65f548e7d72e2e8f6`. Each ID binds the pool, vault owner, ticks and salt.

| Block | Time | Actor and observed result | Local transaction hash |
| ---: | ---: | --- | --- |
| 23 | 2000 | Treasury activated the parity seed, salt 1, [−120, 120). | `0x1fdfc1daaadcb4156ceeedd9d6db6270c3ce352068a3c25c4e62c2a6741d06f7` |
| 25 | 2030 | Treasury checkpointed Q=30. The idle vault held 1,401.826223 of each token. | `0xc5704a15af016bd0728b534fa79405a3b6680e887cd45d7f81b413cf76bc7653` |
| 26 | 2031 | Manager atomically retired salt 1 and installed salt 2. Q=31 and lastAdjustment=2031. | `0x79b5055eee91042c28237550b543363359eaf5c5aa29f84948f2625bd625af0f` |
| 27 | 2090 | Trader offered 700 B for A to tick 120. The fill used 603.584180 B for 598.173776 A, leaving 96.415820 B unspent. Stored tick 120 qualified. Q=90. | `0x11021c16c1678abff86c5728e33a12ad5493b1462b2a007b7e120c28c5dc50f2` |
| 28 | 2180 | Treasury terminated at Q=180. Escrow held 100 B. | `0xc3e1b98b9d3501772a45efc6e15ca1c054753330d0cb07356cc6c07337204d0b` |
| 29 | 2182 | Treasury removed all vault liquidity and collected LP fees. | `0xdfd20568e498032ab1ef86dc35563ff1c90416db9d02eb0bc3fadb90f4af2548` |
| 30 | 2183 | Treasury withdrew both idle balances. The vault held zero A and zero B. | `0x186a834870edce478c68cea60a96a713f72c5aea1b0f9be806190f4d2554ad70` |

The removal returned 598.173776 A and 598.173776 B. The replacement consumed 895.917529 A and 895.917529 B. Both legs had zero fees, leaving 1,104.082470 of each asset idle. The test independently calculated rounded principal from the two boundary prices and read both core keys before and after. Vault-owned L moved from 100,000,000,000 to zero on salt 1 and from zero to 100,000,000,000 on salt 2. All four core liquidity changes in this pool were counted in log order from funding through exit. At most one vault identity held liquidity. After the adjustment the next eligible time was 2061. An otherwise-valid read-only removal simulation at 2031 returned `AdjustmentCooldown()`. A fresh valid window succeeded in simulation at 2090.

Tick 120 is outside the half-open opening band and inside the installed position. The extension still covers the entire agreed band. Under C1 this position continued earning. The downloaded statement covered blocks 15–30 and 19 product events, including both rerange legs and their salts. Persisted qualifying intervals were 30, 1, 59 and 90 seconds. The two checkpoints in the rerange transaction both recorded Q=31. The final 180 s over the original 300 s earned 60 B. The reserve and claimable amount were 60 B, the treasury could refund 40 B, and neither party had pulled compensation.

At exit the vault received 297.743752 A and 1,497.690955 B principal, plus 1.810752 B in LP fees. Including idle assets the treasury actually received 1,401.826222 A and 2,603.584177 B. Escrow held its original 100 B throughout. The browser, statement, token balances, core fee growth and mined receipts agreed. The browser showed pending, mined and stale-position error states. Wrong run, stage, Host, Origin, CSRF token and extra fields were rejected. Two concurrent identical rerange requests produced one successful receipt. Page load and download left the head unchanged. This author replay measures C1 service delivery. The matched-retainer results and buyer-specific economic questions remain as recorded in M6.

### Control boundary and browser replay

The four read RPC methods are `eth_chainId`, `eth_call`, `eth_getCode` and `eth_getBlockByNumber`. The separate action endpoint accepts the current run ID, stage version and an allowlisted action name. The rerange action also requires the seed position ID displayed in the current snapshot. This field is an identity check. The controller computes the authorized target and calldata independently. Each action fixes the actor, contract, calldata and timestamp inside the launcher. The reset endpoint accepts only the run, version and exact typed ID. Both require the literal loopback Host, exact frontend Origin, JSON and the per-run anti-CSRF header. A nonblocking lock serializes writes. Under that lock the controller checks the funded anchor, agreement marker, chain, current head, lifecycle, roles, terms and runtime bindings over owned IPC. Receipt reconciliation precedes the next step. An uncertain submission blocks retries. The pinned Anvil also listens on an ephemeral loopback port with CORS disabled. The application uses the restricted gateway and assumes a trusted local machine. [Controller](../scripts/viewer/journey.py)

With the built frontend and a fresh funded fixture running, use the installed Playwright browser or set `CHROMIUM_PATH` to your installed compatible Chromium. Use the following commands in the same verification shell.

```bash
python3 -B scripts/viewer/artifacts.py --check
npm --prefix viewer run build
node viewer/check-browser.mjs funded
node viewer/check-browser.mjs faults
read -r -p 'Full funded demo run ID to replay and reset: ' demo_run_id
timeout 240s node viewer/check-journey.mjs "$demo_run_id"
```

The journey checker drives the actual page, compares each transaction hash, block time, sender and target against the mined block, and separately reads token balances and escrow rights at that block. The receipt status and revert trace come from the launcher's IPC. The checks cover denied Host/Origin, invalid session credentials, wrong stage or run, extra target fields, unavailable RPC methods, concurrent duplicate activation, replay, transport failure and a stale manifest after reset. Page load and refresh left the funded head unchanged. No uncaught page errors occurred on the completed journey. The narrow-screen layout passed at 390 px. [Browser checker](../viewer/check-journey.mjs)

During development, a browser assertion read the old manifest immediately after pressing reset. The old and newly fetched IDs were equal and the process exited 1 after the successful zero-value retries. The checker now waits up to 45 seconds for a different verified ID to render on the page, confirms the old controls have cleared, then verifies the new manifest and rejects the old credentials. A full replay exited 0. On subsequent failures, stderr includes the action, observed run, head, last receipt and available page/transport errors. An intentional stale-ID invocation exercised that diagnostic at block 27 before any action.

## Agreement statement and JSON export

In **Agreement statement**, select **Build statement**. The section shows the coverage, accepted revision, opening observation and band, service intervals, settlement, token movements and known demo failures. Expand **Ordered product events** for arguments and transaction references. **Download JSON** saves the reconciled statement for the displayed block. A new block or run clears the previous report. A stale snapshot disables download. Building and downloading are read-only. Launchers started before this feature need the updated launcher for the statement route.

The gateway accepts a single evidence request, `GET /statement/<run-id>/<decimal-block>/<block-hash>`. It reads only its verified deployment over owned IPC. The browser's four-method RPC and fixed action allowlist retain their original scope. The collector locates the vault's first code block at or before the funded anchor, verifies the creation receipt and checks block ancestry through the requested hash. It queries the vault, escrow and hook in eight-block windows and compares the ordered results, including topics and data, with receipts from every transaction in those blocks. Limits are 128 blocks, eight transactions per block and 1,024 product events. An unsupported range fails explicitly. [Collector](../scripts/viewer/statement.py)

The export schema is `unison.c1.statement.v1`. It includes the run marker, chain, endpoint, build, terms and hash, all contract addresses, token decimals, block hashes and timestamps, ordered decoded events, signed vault movements, fixed-recipient transfers, as-of custody, obligations and same-block contract reads. Integer quantities and indices are decimal strings. Each interval identifies its originating checkpoint and, if persisted, its ending checkpoint. The collector credits elapsed seconds using the *previous* qualification and checks the cumulative total emitted by the hook. It labels any uncheckpointed tail projected and clips it at the effective stop. Entitlement uses the original duration and a single cumulative floor.

The mock tokens emit no ERC-20 transfer logs. For a financial event the collector checks both sides against historical balance changes in its single-transaction block. An ambiguous multi-transaction transfer block fails reconciliation. Core principal and LP fees enter the vault first. The treasury withdrawal includes idle inventory and those proceeds. Adding the two receipts would count the same assets twice. Known failed demo calls appear separately with their status-zero receipt, hash, and journal-sourced revert data. Zero-value retries can succeed without emitting a product event.

### Checked browser downloads

Build the page and run its loopback preview as above. The check reuses the pinned artifacts and installed Chromium. Set `CHROMIUM_PATH` if the browser is outside Playwright's default location. From the repository root run

```bash
python3 -B scripts/viewer/artifacts.py --check
npm --prefix viewer run build
timeout 240s python3 -Bu scripts/viewer/check_statement.py payment swap expiry
```

The test creates owned, isolated fixtures. It routes the browser's normal gateway origin to a test loopback listener running the actual reader, so an existing demo can stay at its current block. For expiry only, the test explicitly mines an empty observation block at 2307 seconds on its own chain. No browser time control is added. To keep downloaded files, set `STATEMENT_DOWNLOAD_DIR` to an existing directory outside the repository. [Fixture driver](../scripts/viewer/check_statement.py) · [Browser assertions](../viewer/check-statement.mjs)

| Downloaded state | Range / product events | Persisted / projected Q | Earned / paid / reserved | Refunded / refundable |
| --- | --- | ---: | ---: | ---: |
| Funded | 15–22 / 5 | 0 / 0 | 0 / 0 / 0 B | 0 / 0 B |
| Active at +1 s | 15–24 / 8 | 0 / 1 | 0.333333 / 0 / 0.333333 B | 0 / 0 B |
| Terminated with payment blocked | 15–30 / 14 | 180 / 180 | 60 / 40 / 20 B | 0 / 40 B |
| Treasury refunded | 15–34 / 18 | 180 / 180 | 60 / 40 / 20 B | 40 / 0 B |
| Manager paid after restoration | 15–38 / 19 | 180 / 180 | 60 / 60 / 0 B | 40 / 0 B |
| Interrupted then recovered | 15–27 / 12 | 120 / 120 | 40 / 0 / 40 B | 0 / 60 B |
| Effective expiry without finalization | 15–25 / 8 | 0 / 300 | 100 / 0 / 100 B | 0 / 0 B |

Both acceptances and escrow credit were present before or at funded block 22. The final closeout download separated 698.218788 A and 498.228754 B in removed principal, plus 0.301038 A in LP fees, from actual treasury withdrawals of 2,100.346049 A and 1,900.054977 B. It reported both known mined failures. The interrupted position earned 90 s, spent 120 s outside range, then earned another 30 s. The unfinalized expiry export capped the open interval at 2300 and showed no close event.

Each download matched the displayed block and independent viem reads of Q, escrow rights and the actual escrow token balance. The tests rejected missing, duplicate and unordered logs, stale run identity, unknown schema/build, altered earnings and transport failure. Building and saving left the chain head unchanged. A further read-only browser download from the earlier swap run `0x8915e6311994f8eac80556561ce392859a164c9977f23bf99e866267e7255b7c` agreed at block 27, hash `0xf22c6de0c4dd85831e3855adb5d7f811ca15b16f853036a37a75f962185c439a`.

The provider supplies logs, receipts, block headers and historical state. Cross-checks detect inconsistent responses and many omissions. They cannot establish completeness against a provider that consistently withholds evidence. Checkpoints emit qualification, tick and liquidity, but omit the full historical reason bitmask. Failure coverage extends only to the available demo journal. Service pay measures agreed position conditions. M6 found matching liquidity delivery under the bounded retainer, and buyer-specific economic justification remains open.

## Read-only verification

The real browser check uses Playwright Core 1.55.1. Supply an installed compatible Chromium through `CHROMIUM_PATH`, or prepare Playwright's local browser with `viewer/node_modules/.bin/playwright-core install chromium --only-shell`. A slow download can be resumed from the same [Microsoft-hosted build 1193 archive](https://playwright.download.prss.microsoft.com/dbazure/download/playwright/builds/chromium/1193/chromium-headless-shell-linux.zip). On Linux x86-64 the rehearsed archive was 109,413,936 bytes with SHA-256 `7d93c385edba3ac9f10f13037e600353f29f84691f09d26b935bfc117bbceb98`. Verify the digest, extract outside the repository and set `CHROMIUM_PATH` to the extracted `chrome-linux/headless_shell` executable. The checks below assume the fixture and frontend are running. Each browser invocation reads the current state. Issue the indicated commands in the separate fixture terminal.

```bash
node viewer/check-browser.mjs funded
# Fixture: activate
node viewer/check-browser.mjs active
# Fixture: interrupt
node viewer/check-browser.mjs interrupted
# Fixture: terminate
node viewer/check-browser.mjs terminal
node viewer/check-browser.mjs faults
# Save the public manifest outside Git before resetting this exact run.
viewer_old_manifest=$(mktemp)
curl -fsS http://127.0.0.1:18547/deployment.json -o "$viewer_old_manifest"
# Fixture: reset <full-current-run-id>; wait for Ready.
node viewer/check-browser.mjs old-manifest "$viewer_old_manifest"
node viewer/check-browser.mjs funded
```

| Actual fixture state | Block / core tick / owned L | Persisted / projected seconds | Earned = reserved = claimable | Refundable |
| --- | --- | --- | ---: | ---: |
| Funded | 22 / 0 / 0 | 0 / 0 | 0 B | 0 B |
| Qualifying | 24 / 0 / 100,000,000,000 | 0 / 1 | 0.333333 B | 0 B |
| Interrupted | 25 / 120 / 100,000,000,000 | 90 / 90 | 30 B | 0 B |
| Terminated after interruption | 26 / 120 / 100,000,000,000 | 90 / 90 | 30 B | 70 B |

The funded vault held 2,000 A and 2,000 B. After seeding it held 1,401.826223 of each. Escrow held 0 A and 100 B across these stages. Claims and refunds transferred zero during this viewing exercise. Hook failure bits at interruption were 128 (tick outside). At termination they were 130 (also stopped). The browser assertions compare these values with the page, verify a common block for every code/contract read, check the console and check narrow-screen overflow. Fault cases use browser-local response interception. The stale-manifest check uses a real second deployment on the same chain ID.

React, React DOM, viem, Vite and the React type packages declare MIT licenses. TypeScript and Playwright Core declare Apache-2.0. The lockfile also includes transitive ISC and BSD-3-Clause packages. Dependency packages carry their license texts. Product, fixture and upstream Solidity retain their existing notices. [Dependency lock](../viewer/package-lock.json) · [Upstream attribution](../experiments/m1/README.md#attribution-and-license-scope)

The permitted manager path has an author browser replay. A6 still needs another developer to reproduce the pinned setup and rehearse the full demonstration across fresh runs. The local receipt list lives only for its run. The M6 matched retainer delivered identical tested liquidity. Customer acceptance and economic justification remain open.


## Workflow boundary

The launcher performs draft creation, acceptance and funding before the page starts. Browser controls cover prepared post-funding journeys with fixed disposable actors. They are not a general wallet-connected onboarding interface. Run setup and lifecycle contract tests separately when assessing those earlier transitions. In WSL, confirm `command -v node npm` selects Linux executables before building or starting preview.
