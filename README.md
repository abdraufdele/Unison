# Unison

**A Uniswap v4 hook that measures qualifying liquidity time and settles manager pay from a separate budget, while the treasury retains ownership of its assets.**

![Unison architecture: treasury principal in AgreementVault, service measured by ServiceHook, and manager pay in CompensationEscrow](docs/assets/banner.svg)

![Status: Solidity 0.8.26, 131 tests passed in the dated verification run, mock testnet deployment, unaudited prototype](docs/assets/status.svg)

[Judge summary](#judge-summary) · [Mechanism](#9-core-mechanism) · [Run it](#setup) · [Addresses](#15-deployed-addresses-and-transactions) · [Demo](#16-demo-video-and-live-app)

## Judge summary

- **Built:** revision-bound consent, exact funding, bounded manager operations, a position-specific service clock, separate compensation, independent treasury closeout, and a contract-backed viewer/wallet workspace.
- **Fresh verification, 4 December 2026:** 131 Foundry tests passed across 19 suites; zero failures or skips. See [testing](#13-testing-and-verification).
- **Public evidence:** the retained Unichain Sepolia record and journal establish mock deployment, both acceptances, funding and manual reference publication. They do **not** establish public activation or earned compensation.
- **Local evidence:** complete lifecycle scenarios include earning, blocked compensation payment, independent principal recovery, protected unpaid earnings and terminal refunds. Local/fork evidence is distinct from public transactions.
- **Scope:** one treasury, one manager, one ordered pair, one fixed-fee pool, one active position and one fixed period. No token issuance, shares, AI manager, marketplace or renewal.

The browser's treasury and manager addresses in the recorded public demo are two accounts controlled by the author. This demonstrates separate roles, not independent customer adoption.

## Table of contents

1. [Title and judge summary](#unison)
2. [The problem](#2-the-problem)
3. [The solution](#3-the-solution)
4. [Why a v4 hook and the design contribution](#4-why-a-v4-hook-and-the-design-contribution)
5. [UHI11 theme](#5-uhi11-theme)
6. [Architecture](#6-architecture)
7. [Actor flows](#7-actor-flows)
8. [Hook permissions](#8-hook-permissions)
9. [Core mechanism](#9-core-mechanism)
10. [Contract and folder map](#10-contract-and-folder-map)
11. [Integrations](#11-integrations)
12. [Security](#12-security)
13. [Testing and verification](#13-testing-and-verification)
14. [Setup, build and deployment](#setup)
15. [Addresses and transactions](#15-deployed-addresses-and-transactions)
16. [Video and live app](#16-demo-video-and-live-app)
17. [Limitations and roadmap](#17-known-limitations-and-roadmap)
18. [Team and licenses](#18-team-and-licenses)

## 2. The problem

A treasury can agree to pay a manager for keeping liquidity available, but paying a flat retainer does not itself distinguish qualifying service from time outside the agreed conditions. Giving a manager broad custody also creates a separate authority problem.

**Illustrative example using the implemented demo terms:** a 100 B budget covers 300 seconds. If the position qualifies for 180 seconds, proportional service pay is 60 B. If 40 B was already claimed, 20 B remains owed to the manager and 40 B is unearned. Refunding 60 B would wrongly consume the unpaid manager reserve.

This is a settlement and authority problem. The service metric does not prove manager effort, trading profit, a competitive market price or sufficient execution depth for every order.

![Before and after Unison: a flat retainer versus measured settlement of a 100 B budget with 60 B earned, 40 B paid, 20 B reserved and 40 B refundable](docs/assets/before-after.svg)

## 3. The solution

Both parties accept the same terms hash. The treasury deposits principal into the vault and a separate payment budget into escrow. At activation, a fresh opening reference fixes the service band and the vault opens its position.

The manager may add, remove or rerange liquidity only through the vault's bounded operations. The hook measures how long the actual position satisfies the conditions. Escrow converts that time into cumulative earned payment.

After termination or expiry, the treasury can remove liquidity and withdraw idle balances without manager cooperation. Claims and refunds are separate calls: failure to pay compensation does not make compensation settlement a prerequisite for principal exit.

## 4. Why a v4 hook and the design contribution

A third-party swap can move the pool's tick out of the managed position. A vault alone does not receive a callback for that swap. `ServiceHook.afterSwap` runs in the swap transaction, credits the elapsed interval under the **old** condition, then samples the new core tick and position liquidity.

`beforeAddLiquidity` admits only an exact add leg armed by the bound vault. This is paired with vault checkpoints around manager adjustments; the hook does not independently enforce every custody or removal rule.

The design contribution is the combination of position-linked service measurement, bounded treasury-owned management, and separately funded enforceable payment rights. No claim of first-ever invention or verified market novelty is made.

In the [matched local comparison](docs/M6-COMPARISON.md), the two managed arrangements delivered the same liquidity, fills and fees. Unison changed payment settlement in interrupted cases and added cost. A refund redistributes the budget; it is not by itself new joint economic value. Buyer-specific justification remains open.

## 5. UHI11 theme

Project ID recorded in the repository: **HK-UHI11-1275**.

The chat identifies **Active Management / Curation** as the intended category. The implementation fits through bounded management of a treasury-owned v4 position and payment tied to an explicit service condition. It does not implement an automated trading strategy or a marketplace.

**TODO:** confirm the exact official theme wording and submission requirements against the organizer's checklist. That checklist was not supplied with this README request. The repository's [judge questions](docs/M8-JUDGE.md) and [submission checklist](docs/M8-SUBMISSION.md) are preparation records, not proof of organizer acceptance.

## 6. Architecture

An externally owned account (EOA) is a normal wallet account. A Safe is a threshold smart account; the tested Safe flows require their configured owners to authorize actions.

```mermaid
flowchart LR
    T["Treasury"] -->|"accept / fund / activate"| V["AgreementVault"]
    M["Manager"] -->|"accept / add / remove / rerange"| V
    V -->|"unlock / modifyLiquidity"| P["PoolManager"]
    P -->|"beforeAddLiquidity / afterSwap"| H["ServiceHook"]
    V -->|"beforeAdjustment / installPosition"| H
    V -->|"credit"| E["CompensationEscrow"]
    E -->|"checkpoint / projectedSeconds"| H
    E -->|"claim: fixed recipient"| M
    E -->|"refund: fixed recipient"| T
    V -->|"withdrawIdle"| T
    R["IOpeningReferenceAdapter"] -->|"observation"| V
```

The vault owns the core position directly; it does not rely on a PositionManager NFT. Principal and collected liquidity-provider (LP) fees remain in vault/core custody until treasury recovery. The escrow holds the separate B compensation budget.

### Swap sequence

```mermaid
sequenceDiagram
    participant C as PoolManager
    participant H as ServiceHook
    Note over C: PoolManager.swap changes pool state
    C->>H: afterSwap
    H->>H: authenticatePool
    H->>H: checkpointInterval(true)
    H->>H: accrueInterval
    H->>C: getSlot0 / getPositionLiquidity
    Note over H,C: StateLibrary reads through PoolManager.extsload
    H->>H: publishCheckpoint
    H-->>C: afterSwap selector, zero hook delta
```

### Manager add / remove / rerange sequence

```mermaid
sequenceDiagram
    actor M as Manager
    participant V as AgreementVault
    participant H as ServiceHook
    participant P as PoolManager
    M->>V: add / remove / rerange
    V->>V: beforeAdjustment
    V->>H: beforeAdjustment
    Note over H: Credit old qualification first
    V->>P: unlock
    P->>V: unlockCallback
    alt Positive liquidity leg
        V->>H: armAdd
        V->>P: modifyLiquidity
        P->>H: beforeAddLiquidity
        H-->>P: consume pendingAdd
    else Negative liquidity leg
        V->>P: modifyLiquidity
        Note over P,H: No remove hook permission enabled
    end
    V->>P: sync / settle / take
    Note over V,P: settleCurrency uses the direction needed by each token
    V->>V: afterAdjustment / publishPosition
    V->>H: installPosition
    Note over V,H: rerange repeats remove and add legs atomically
```

Private helper calls are shown to explain ordering. Treasury `exitLiquidity` is a separate terminal path, not a manager adjustment.

## 7. Actor flows

| Actor | Built flow | Boundary |
| --- | --- | --- |
| Treasury | Create vault; revise bindings before funding; accept current hash; approve exact A/B amounts; fund; activate; terminate; exitLiquidity; withdrawIdle | Activation must pass current preflight before the original cutoff. Principal receipt is a separate transaction from removal. |
| Manager | Accept current hash; inspect position; add/remove/rerange using current position ID, terms hash and Bounds | Only while Active, subject to cooldown, execution window, tick/range, inventory and token amount limits. No arbitrary recipient or generic execution. |
| Either party / any caller | Trigger escrow claim/refund to their fixed recipients; checkpoint; finalizeExpiry; cancel an unactivated agreement after cutoff | Permissionless triggering cannot change the recipient. Refund requires terminal status. Only treasury may cancel before cutoff. |
| Trader | Swap through the pool | afterSwap updates qualification; Unison does not require the trader to submit a separate service checkpoint. |
| Safe owners / executor | Prepare and inspect typed Safe actions; collect threshold signatures; execute and reconcile outer and inner outcomes | Safe ownership is exercised in local/fork tests. Connecting one owner wallet is not sufficient Safe authorization. |
| Reviewer | Inspect terms, receipts, snapshots and exported statements; independently verify against a trusted creation anchor | Archive/RPC availability and trace coverage can make verification incomplete. |

```mermaid
stateDiagram-v2
    [*] --> Draft
    Draft --> Draft: revise clears both consents
    Draft --> Accepted: accept by both parties
    Accepted --> Draft: revise
    Accepted --> Funded: fund
    Draft --> Cancelled: cancel
    Accepted --> Cancelled: cancel
    Funded --> Cancelled: cancel
    Funded --> Active: activate
    Active --> Terminated: terminate before scheduledEnd
    Active --> Expired: block.timestamp reaches scheduledEnd
    Terminated --> [*]
    Cancelled --> [*]
    Expired --> [*]
```

These are the actual `AgreementVault.State` names. Terminal states still permit recovery, claims and refunds. Expiry is effective by time even before `finalizeExpiry` persists the close. Passing the activation cutoff alone does not turn an unactivated vault into `Expired`; it prevents activation and makes cancellation permissionless.

## 8. Hook permissions

The constructor requires exactly **0x0840**: `BEFORE_ADD_LIQUIDITY_FLAG | AFTER_SWAP_FLAG`. CREATE2 salt mining is required to obtain the matching address bits.

| Permission / callback | Enabled | What it does |
| --- | --- | --- |
| beforeAddLiquidity | Yes | Authenticate PoolManager and the complete pool key; require sender == vault; match and consume the one-use pendingAdd hash of parameters and operation data. |
| afterSwap | Yes | Authenticate core/pool; accrue the old qualifying interval; observe the installed position's actual tick/liquidity; emit ServiceCheckpoint; return zero hook delta. |
| before/after initialize, afterAddLiquidity, before/afterRemoveLiquidity, beforeSwap, before/afterDonate | No | No callbacks registered for these permissions. |
| All hook-return-delta permissions | No | No custom swap or liquidity return-delta accounting. |

The pool uses a fixed fee of 3,000 pips (0.3%). Unison does not dynamically change fees. Hooks and pool bindings cannot be detached from the existing pool after termination.

## 9. Core mechanism
<a id="how-one-second-becomes-payable"></a>

A **tick** is v4's discrete price index. **Liquidity L** is the pool's raw liquidity measure, not a dollar value. A position is identified by pool ID, vault owner, lower/upper ticks and salt.

### Qualification

During the active period, service qualifies when the installed identity matches core liquidity, liquidity is at least the minimum, its range covers the fixed opening band and obeys the permitted range rules, and:

```text
positionLower <= observedTick < positionUpper
```

The upper edge is excluded. Passive qualifying liquidity earns time even when its manager does nothing.

At parity, the demo opening band is `[-120, 120)`. Tick 120 stops that seed position qualifying. A permitted extension to `[-180, 180)` can include the same tick while still covering the opening band. Feasibility depends on available inventory and all execution checks.

### Accounting

```text
t = min(block.timestamp, scheduledEnd)
Q_new = Q_stored + (storedQualified ? t - lastCheckpoint : 0)

earned     = floor(fundedBudget * projectedSeconds / originalDuration)
claimable  = earned - claimed
reserved   = claimable
refundable = terminal ? fundedBudget - earned - refunded : 0
accounted  = fundedBudget - claimed - refunded
```

`FullMath.mulDiv` performs the cumulative base-unit calculation. It does not round each interval independently. `stopClock` freezes early termination; later calls cannot accrue beyond the stop or scheduled end.

| State | Source |
| --- | --- |
| revision, accepted revisions, bindings, start, scheduledEnd, recordedStop, funded principal, position salt/ticks/liquidity | AgreementVault |
| qualifyingSeconds, lastCheckpoint, storedQualified, observedTick, observedLiquidity, positionSalt, pendingAdd | ServiceHook |
| fundedBudget, claimed, refunded; derived earned/claimable/reserved/refundable | CompensationEscrow |

The [service clock](docs/SERVICE-CLOCK.md) distinguishes persisted seconds from the projected tail. Onchain `earned()` uses the live projection; transfers checkpoint before calculating entitlement.

### Fixed C1 parameters

C1 is the implemented candidate agreement, not a generally configurable product.

| Parameter | Value in code |
| --- | --- |
| Pair / inventory | Two ordered six-decimal tokens; 2,000 A + 2,000 B |
| Separate budget / duration | 100 B / 300 seconds |
| Fee / tick spacing | 3,000 pips / 60 |
| Opening reference | Eight-decimal positive complete price; correct source/pair/decimals; age <= 60 seconds |
| Reference band | 100 basis points either side of reference, rounded by OpeningBand to usable ticks |
| Seed / minimum / maximum L | 100,000,000,000 / 100,000,000,000 / 200,000,000,000 |
| Maximum width / edge extension | 480 ticks / 120 ticks per edge |
| Gross input cap | 2,000 A and 2,000 B per checked leg, further limited by caller Bounds |
| Adjustment cooldown / execution window | 30 seconds / at most 30 seconds |
| Activation cutoff | Constructor timestamp + one day; revisions do not reset it |

A removal may reduce L below the qualifying threshold. That stops service qualification; it does not fabricate a minimum-L guarantee.

### Worked settlement

For 100,000,000 B base units, 180 qualifying seconds and original duration 300:

```text
earned = floor(100000000 * 180 / 300) = 60000000 = 60 B
claimed = 40 B
reserved = 60 - 40 = 20 B
terminal refundable = 100 - 60 = 40 B
```

If manager payment fails, the failed call rolls back its payment accounting. Treasury principal exit and the 40 B refund remain separate. A later successful claim pays the unchanged 20 B reserve. See the [recorded local payment failure journey](docs/LOCAL-VIEWER.md#run-the-payment-failure-journey).

## 10. Contract and folder map

| Path | Role |
| --- | --- |
| [src/AgreementVault.sol](src/AgreementVault.sol) | Consent, terms, funding, bounded operations, core ownership and recovery |
| [src/ServiceHook.sol](src/ServiceHook.sol) | Add admission, qualified service clock, core observations |
| [src/CompensationEscrow.sol](src/CompensationEscrow.sol) | Separate cumulative earnings, claims, reserves, refunds |
| [src/OpeningBand.sol](src/OpeningBand.sol), [OpeningQuote.sol](src/OpeningQuote.sol), [SeedPool.sol](src/SeedPool.sol) | Opening band, seed feasibility and math |
| [src/IOpeningReferenceAdapter.sol](src/IOpeningReferenceAdapter.sol) | Source/pair/scale/completeness/timestamp observation interface |
| [src/ExactToken.sol](src/ExactToken.sol) | Exact balance-delta transfers and custody reentrancy lock |
| [script/](script/) | Typed Foundry deployment and interaction entry points |
| [scripts/ops/](scripts/ops/) | RPC validation, wallet coordinator, Safe preparation, receipts, statements and independent invoice verification |
| [scripts/viewer/](scripts/viewer/) | Artifact generation/checks, local demo launcher and browser replay |
| [test/](test/) | Unit, integration, fuzz, invariant tests and fixtures |
| [config/](config/) | Network configurations and retained public mock deployment |
| [viewer/](viewer/) | React/TypeScript/Vite viewer, RainbowKit/Wagmi/Viem wallet UI and lockfile |
| [lib/](lib/) | Exact upstream Git submodules |
| [docs/](docs/) | Specifications, runbooks, evidence, reviewer/submission checklists |
| [experiments/](experiments/) | Preserved M1 and matched comparison evidence; not a full-product claim |

## 11. Integrations

**Formal partnerships: none evidenced.** The following are implemented dependencies/integrations, not endorsements or prize eligibility claims. Links point to inspected lines at the code revision reviewed for this README.

| Integration | Actual use | Source |
| --- | --- | --- |
| Uniswap v4-core | PoolManager, callbacks, StateLibrary reads, position identity, full-precision math | [ServiceHook imports, L4](https://github.com/abdraufdele/Unison/blob/f619e7257674e5947d2a6ba2dcde7c1a9b44dc29/src/ServiceHook.sol#L4), [vault unlock, L672](https://github.com/abdraufdele/Unison/blob/f619e7257674e5947d2a6ba2dcde7c1a9b44dc29/src/AgreementVault.sol#L672) |
| Safe v1.4.1 | Local/fork threshold-account lifecycle and recovery tests; typed action preparation and receipt verification | [Safe lifecycle test, L8](https://github.com/abdraufdele/Unison/blob/f619e7257674e5947d2a6ba2dcde7c1a9b44dc29/test/integration/SafeLifecycle.t.sol#L8), [package preparation, L55](https://github.com/abdraufdele/Unison/blob/f619e7257674e5947d2a6ba2dcde7c1a9b44dc29/scripts/ops/safeAccept.py#L55) |
| RainbowKit / Wagmi / Viem | Wallet selection, provider discovery, connection state and Ethereum interaction | [wallet connection imports, L3](https://github.com/abdraufdele/Unison/blob/f619e7257674e5947d2a6ba2dcde7c1a9b44dc29/viewer/src/walletConnection.tsx#L3) |
| OpenZeppelin ERC20 | Six-decimal DemoToken fixture, not vault authorization or an audit | [DemoAssets import, L4](https://github.com/abdraufdele/Unison/blob/f619e7257674e5947d2a6ba2dcde7c1a9b44dc29/script/fixtures/DemoAssets.sol#L4) |

The configured connector is installed/injected wallet discovery, including EIP-6963. WalletConnect/mobile and a Safe App connector are not configured merely because transitive packages are installed. No production oracle integration is shipped: `DemoReference.refresh()` is a publisher-restricted fixed parity timestamp refresh on supported demo chains.

## 12. Security

**Experimental and unaudited.** Tests are evidence for their exercised scenarios, not a security audit.

| Risk / assumption | Implemented mitigation or remaining limit |
| --- | --- |
| Unauthorized add or forged callback | Exact core/pool authentication and vault sender; one-use hash-bound pendingAdd; constructor enforces callback bits. |
| Forged unlock / stale operation | unlockCallback requires bound core and exact pendingUnlock; manager calls bind terms, position ID, actual liquidity, time, tick interval and token limits. |
| Manager drains or redirects principal | Fixed recipients; narrow add/remove/rerange API; no arbitrary call/delegatecall, route choice or manager withdrawal. LP fees settle to vault custody. |
| Stale consent / altered terms | Both accepted revisions must match current terms; revise clears consent; funding closes edits; chain/vault-specific terms hash. |
| Rounding or backdated service | Credit old condition before changes; clip period time; cumulative full-precision flooring; no duration reset at checkpoint. |
| Refund consumes unpaid earnings | Refund excludes total earned, including unpaid reserve. claim/refund use fixed recipients and nonReentrant. |
| Transfer failure or token reentrancy | ExactToken checks sender and recipient balance deltas; custody lock; failed calls revert their own effects. Truthful balances and exact non-rebasing transfers remain assumptions. |
| Oracle manipulation / stale opening | Bind source/pair/decimals; positive complete nonfuture timestamp; <=60-second freshness at activation. The shipped mock publisher is trusted and is not a production oracle. |
| Price moves / adverse inventory | Bounds limit execution but do not eliminate inventory loss, front-running or opportunity cost. Raw L is not guaranteed dollar depth. |
| Recovery liveness | No manager signature, fresh reference, claim or refund required for principal exit. Functioning core/contracts, transferable principal tokens and transaction inclusion remain required. |
| RPC history / attribution | Pinned-block reads, runtime/binding checks, journals, receipt and custody reconciliation; ambiguous evidence stays pending. Some Safe, adjustment, settlement and invoice paths can require unavailable sibling traces. |
| Safe ownership | Threshold owners must cooperate to authorize treasury actions. A connected owner is not equivalent to the Safe account. |
| Frontend / coordinator | Loopback/local controls bind endpoint, chain and run; wallet interaction requires explicit review. Localhost is not a public hosted service. |

The hook must remain paired with the verified vault. Manager removal is enforced by the vault, not a beforeRemoveLiquidity hook. The old-state checkpoint mutation specifically tests this composition.

No guarantee is made of recovering the original token quantities or their original market value. `withdrawIdle` pays both token legs atomically; a failed principal-token transfer remains a principal recovery constraint.

## 13. Testing and verification

Fresh execution on **4 December 2026**, against code revision `f619e7257674e5947d2a6ba2dcde7c1a9b44dc29` before this documentation edit:

```text
Ran 19 test suites in 29.70s (76.57s CPU time):
131 tests passed, 0 failed, 0 skipped (131 total tests)
```

Timing is a single local run, not a benchmark claim.

| Check | Result |
| --- | --- |
| make init; make prerequisites | Passed with native pinned tools; Safe release artifacts and historical import hashes verified |
| make fmt-check | Passed; no formatting edits |
| make sizes (includes root and fixture builds) | Passed; AgreementVault 23,891 runtime bytes, ServiceHook 4,738, CompensationEscrow 2,986, OpeningQuote 4,895 |
| make test | 131 passed / 0 failed / 0 skipped, 19 suites; default seed 0x19112026 |
| make artifacts | Both read and wallet ABI/build identity checks passed |
| make m6 | Published comparison checker verified 21 lifecycles, 45 orders and 150 receipt rows including setup; no fresh economic measurement |
| make viewer-install | Passed with locked dependencies; peer and install-script warnings were emitted |
| make viewer-build | TypeScript and Vite passed; Vite reported built in 22.11s |
| make browser | Passed on owned disposable chains, including the actual demo/preview targets, receipt/balance checks, payment-failure recovery and swap interruption/return; owned services were stopped |
| make deps | **Failed**: npm ls returns ELSPROBLEMS for react@19.1.1 against a transitive React peer constraint; this remains after clean npm ci |
| README links and visuals | Relative paths and README anchors resolve; SVG XML validated and explanatory illustrations visually inspected; all four Mermaid blocks rendered locally and in GitHub hosted diagram frames, with no render errors; both explanatory images loaded on GitHub |

Coverage includes revision/consent errors, funding and exact transfers, reference validation and activation feasibility, manager limits, real-core swaps, time boundaries, compensation/refund accounting, terminal reconciliation, Safe ownership and recovery. Parameterized fuzz suites use the configured seed; the stateful invariant profile is 64 runs at depth 64 with fail_on_revert enabled.

**TODO:** resolve the frontend transitive React peer compatibility issue in a separate dependency change. This task changes no package pins or lockfiles. Successful build/test results do not turn the failing dependency-tree check into a pass.

Historical [mutation evidence](docs/TECHNICAL-RECHECK.md#mutation-replay) records detection of omitted old-state checkpoints, stolen earned reserves, post-expiry management and payment-dependent principal exit. The historical mutations were not rerun during this README task. The browser rehearsal was rerun successfully as recorded above. [Independent rehearsal checklist](docs/A6-REVIEWER.md) remains separate from author tests.

## 14. Setup, build and deployment
<a id="setup"></a>

### Provisioned development environment

Use native **Linux x86-64 / WSL2** tools. Windows Node/npm selected through WSL PATH can fail against UNC paths. The checked tool versions are:

| Tool | Pin |
| --- | --- |
| Foundry forge/cast/anvil | 1.8.7, commit 985eeea031d79922cd654d4e94e6c3701e1c7d73 |
| Solidity | 0.8.26+commit.8a97fa7a; local binary at ~/.svm/0.8.26/solc-0.8.26 |
| Node / npm | 22.19.0 / 11.21.3 |
| Python / direct packages | Python 3.12 used here; exact direct pins in requirements-dev.txt |
| EVM / optimizer | Cancun; via IR; optimizer enabled, 200 runs |

Install the exact tools and the packages listed in [requirements-dev.txt](requirements-dev.txt) before the checks. The following commands assume this provisioned environment; they do not install the operating-system toolchain. See [dependency pins](docs/DEPENDENCIES.md) and [operations](docs/OPERATIONS.md) for provisioning details.

### Checkout and build

```bash
git clone --branch development --single-branch https://github.com/abdraufdele/Unison.git unison
cd unison
make init
make prerequisites
make viewer-install
make build
make sizes
make test
make artifacts
make viewer-build
make m6
```

The clone command and directory change were verified in an isolated temporary checkout. Initialization, prerequisite checks, locked install and build/test commands were executed on the active provisioned checkout, not asserted as a fresh-machine tool installation.

Use the development branch for this README and current assets. Main may point to an older authorized merge. No merge into main is implied by this update.

### Run the existing local demonstration

These are long-running processes in separate terminals, from the repository root:

```bash
# Terminal 1: owned disposable chain and fixed-actor demo
make demo
```

```bash
# Terminal 2: compiled frontend
make viewer-preview
```

Open [http://127.0.0.1:5173/](http://127.0.0.1:5173/) on the same computer. Select the displayed funded run, then follow the [local viewer journey](docs/LOCAL-VIEWER.md) or [timed script](docs/M8-DEMO.md). The launcher creates a disposable mock fixture; it is not the public funded agreement.

For wallet-driven ordinary-account and Safe local flows, see [wallet lifecycle instructions](docs/LOCAL-VIEWER.md) and the `wallet-lifecycle` Make target. Its IPC, manifest and journal must belong to the same run; do not reuse another fixture's manifest.

### Public wallet workspace

The backend entry point is `scripts/ops/walletOperator.py --sepolia`; it requires the mined manifest, actual vault, trusted creation anchor hash and a private local journal path. See its `--help` and [participant rehearsal](docs/PARTICIPANT-REHEARSAL.md). It defaults to loopback port 4174. Wallet review, simulation and receipt reconciliation happen before/after separately approved wallet submission.

For the retained public fixture, use the [manifest below](#15-deployed-addresses-and-transactions), vault address and anchor block hash. An RPC provider must support its historical reads and required verification methods. A provider error is not permission to clear a pending transaction lock.

### Deployment entry points

The [Foundry runbook](docs/FOUNDRY-OPERATIONS.md) covers reviewed configuration and typed scripts:

- Local: `script/deploy/DeployLocal.s.sol`.
- Unichain Sepolia: `script/deploy/DeployUnichainSepolia.s.sol`.
- Mainnet preparation: `script/deploy/DeployUnichainMainnet.s.sol`; this does not establish production readiness.

The following **public deployment** command is documented, not executed during this README task. It requires a reviewed private config, new manifest path, encrypted keystore account and explicit network confirmation:

```bash
make foundry-broadcast-sepolia CONFIG=.local/ops/reviewed-sepolia.json MANIFEST=.local/ops/new-sepolia.json ACCOUNT=treasury CONFIRM_CHAIN=1301
```

It spends test ETH and creates a new agreement. Do not run it to resume the existing agreement. Never put signing keys, credential-bearing RPC URLs or .env values in Git or frontend code.

## 15. Deployed addresses and transactions

**Unichain Sepolia, chain ID 1301; mock assets and manual parity reference.** These addresses come from the retained [deployment manifest](config/deployments/unichain-sepolia-mock.json), not from a simulation address or a new live query.

| Contract | Address / explorer |
| --- | --- |
| AgreementVault | [0xe0390Fac22da3BF0e86cAC7BB6d0a0629B64C57B](https://sepolia.uniscan.xyz/address/0xe0390Fac22da3BF0e86cAC7BB6d0a0629B64C57B) |
| ServiceHook | [0x574aF36df1C84eafeAa27571aF193838e0e5c840](https://sepolia.uniscan.xyz/address/0x574aF36df1C84eafeAa27571aF193838e0e5c840) |
| CompensationEscrow | [0x901140aE7899C13ab967AA351BF92D28645D0838](https://sepolia.uniscan.xyz/address/0x901140aE7899C13ab967AA351BF92D28645D0838) |
| PoolManager, existing core | [0x00B036B58a818B1BC34d502D3fE730Db729e62AC](https://sepolia.uniscan.xyz/address/0x00B036B58a818B1BC34d502D3fE730Db729e62AC) |
| Mock A | [0x44bB91E305CaE30871628f463e3ecfDa165E2d20](https://sepolia.uniscan.xyz/address/0x44bB91E305CaE30871628f463e3ecfDa165E2d20) |
| Mock B | [0x67Ef88E30A8713b56b2357500d2a350dA4f03912](https://sepolia.uniscan.xyz/address/0x67Ef88E30A8713b56b2357500d2a350dA4f03912) |
| DemoReference | [0xEE49064e1036Ae66eb757f76B1483caD6Dd96835](https://sepolia.uniscan.xyz/address/0xEE49064e1036Ae66eb757f76B1483caD6Dd96835) |
| OpeningQuote | [0x1423f7f3b4A601FA97448dDB5a74a2B79A2e319f](https://sepolia.uniscan.xyz/address/0x1423f7f3b4A601FA97448dDB5a74a2B79A2e319f) |
| HookInstaller | [0xb615c9A5e097Af4F3A80d5C513D0FBc4E9663c84](https://sepolia.uniscan.xyz/address/0xb615c9A5e097Af4F3A80d5C513D0FBc4E9663c84) |

The seed's creation anchor is block **69457679**, hash `0x11a01fa43d58366b4e5e33347b815df94fd50699f3a858964b9f5fe736020866`. The deployment record includes constructor bytes, CREATE2 salt/init hash, runtime hashes and nine seed receipts. It records a dirty worktree at creation; an advertised Git revision alone is not an exact reproduction of those deployed artifacts.

| Retained lifecycle evidence | Transaction |
| --- | --- |
| Treasury accepts revision 2 | [0xecf13a7ed57892260f6382943eb98a7664aa80312aa9d7712b7a2d9056a7486b](https://sepolia.uniscan.xyz/tx/0xecf13a7ed57892260f6382943eb98a7664aa80312aa9d7712b7a2d9056a7486b) |
| Manager accepts revision 2 | [0x0f276995f735eb75ff8eef923d38dc7c4529b092495e26e5f57f9410e0101500](https://sepolia.uniscan.xyz/tx/0x0f276995f735eb75ff8eef923d38dc7c4529b092495e26e5f57f9410e0101500) |
| Exact token A approval | [0xcfcac84f63215d42d6f33fb977a446812443bec5e49ec6bf2452a08a1bab5624](https://sepolia.uniscan.xyz/tx/0xcfcac84f63215d42d6f33fb977a446812443bec5e49ec6bf2452a08a1bab5624) |
| Funding, block 69478099 | [0x44e1ff4663f53c1c701eca66a0b3679bcfa6bcb8dea8594b03269ff44219d2d6](https://sepolia.uniscan.xyz/tx/0x44e1ff4663f53c1c701eca66a0b3679bcfa6bcb8dea8594b03269ff44219d2d6) |
| Reference publication, block 69493013 | [0x01f380442fe5eac441537acfd10d2cfb877b54196fd1d324c57364f3ed825ddc](https://sepolia.uniscan.xyz/tx/0x01f380442fe5eac441537acfd10d2cfb877b54196fd1d324c57364f3ed825ddc) |

The retained funding record reconciles 2,000 A + 2,000 B in the vault, 100 B credited in escrow and zero remaining vault allowances. It does not establish current balances indefinitely. The retained revision-2 terms hash is `0x085d605d0a0aeb2befa30ffadb79ce24d9d0ea687d88e6651ad2018695da198f`.

**TODO:** add confirmed public activation, compensation and closeout receipts if those actions are completed. Public activation is not claimed here. **TODO:** record actual explorer source-verification status; explorer links alone do not prove verified source.

## 16. Demo video and live app

| Item | Status |
| --- | --- |
| Demo video | **TODO:** final accessible URL and measured duration |
| Public hosted app | **TODO:** deployed URL and access check; loopback is not a hosted app |
| Existing local app | Reproducible on the operator's machine using the setup above |
| Public wallet workspace | Local backend serves the Unichain Sepolia agreement; requires the matching manifest, anchor and journal |
| App screenshot | **TODO:** add a clean real capture with stage/network/run visible; do not use an invented dashboard |
| Full lifecycle video evidence | Use local/fork footage with its environment labelled; public funding footage must not be described as public activation |

The generated PNG brand assets remain in [docs/assets/](docs/assets/). This README uses original explanatory SVGs, which are diagrams rather than app screenshots.

## 17. Known limitations and roadmap

**Built but bounded:** fixed C1 constants, one period, one pair and direct vault-owned position; six-decimal exact-transfer tokens; fixed recipients; mock parity reference; installed/injected wallet support; tested ordinary-account and Safe flows.

**Known limitations:** no production audit; no guarantee of profit or original principal value; hook remains attached after close; passive liquidity can earn; the service band is fixed at opening rather than following fair value; funding is not activation; a 60-second observation can expire during review/inclusion; complete receipt attribution can require archive reads or sibling traces. The frontend dependency tree has compatibility warnings; see the fresh results above.

**Remaining work, not shipped promises:** complete the public lifecycle with confirmed receipts; confirm submission media and access; obtain independent reproduction; validate customer terms and buyer-specific economics; review a production token pair and suitable independent reference; conduct security review before any real-fund use. Mobile/WalletConnect or broader product features need separate implementation and evidence.

**TODO:** independent A6 reviewer identity, date and results. **TODO:** customer decisions and cost justification. These are not replaced by author-run tests.

## 18. Team and licenses
<a id="reuse-and-licenses"></a>

Repository maintainer: [@abdraufdele](https://github.com/abdraufdele). **TODO:** confirm the preferred public team names, roles and contact links; Git author metadata alone is not a team roster.

Project-owned Solidity files inspected in `src/` declare **MIT** SPDX headers. A root project-wide LICENSE file is absent. **TODO:** confirm/add the intended repository-wide license in a separately authorized change; do not infer that all repository content is MIT.

Upstream code retains its own notices: v4-core includes file-specific BUSL-1.1/MIT, Solmate Owned is AGPL-3.0-only, Safe source includes LGPL-3.0-only, and OpenZeppelin ERC20 is MIT. Foundry libraries, frontend packages and transitive dependencies retain their respective licenses. See [pinned dependency attribution](docs/DEPENDENCIES.md), [viewer package lock](viewer/package-lock.json) and [preserved M1 provenance](experiments/m1/README.md#attribution-and-license-scope). OpenZeppelin is used by the demo ERC20 fixture; its inclusion does not certify the project.

The selected logo and generated PNG graphics were created with the built-in image generation tool; its model name was not disclosed. The explanatory SVGs are original project diagrams. No partner logos or fabricated app captures are used.
