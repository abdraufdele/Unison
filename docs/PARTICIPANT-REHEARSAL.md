# Participant rehearsal

Use an actual injected wallet extension on the **same machine** as the loopback operator. Each person controls their own disposable wallet in a separate browser profile, unlocks it themselves and locks it before handing back the machine. Share only public account addresses with the facilitator. Keep wallet recovery material inside its owner’s custody. The facilitator prepares mock assets and records observations. [Operator trust boundary](LOCAL-VIEWER.md#operator-trust-boundary-and-hosting-prerequisites)

| Role | Responsibility |
| --- | --- |
| Ordinary treasury | Creates the ordinary vault, approves and funds it, activates, terminates and recovers principal. |
| Manager | Independently reviews the mandate, accepts the current hash, adjusts the position and receives earned B at the fixed recipient. |
| Three Safe owners | Control the Safe treasury together. Two different owners independently sign each protected proposal. The third is an alternate. Each owner’s personal wallet is distinct from the Safe. |
| Executor | Creates the supporting contracts on the disposable chain for the Safe vault and submits threshold-signed calls. Pays local transaction gas. |
| Fixture sponsor | Facilitator-controlled Anvil account supplies gas and mock assets and initializes the participant Safe. The rehearsal uses six separately controlled external addresses for its participant roles. |

## Facilitator startup and shutdown

On the prepared checkout use a fresh directory per disposable node. For a new checkout provision the repository’s pinned dependencies first (`make init prerequisites build viewer-install`, with the required local Foundry, Python and Node dependencies installed). In terminal one, start an unforked node with private IPC and loopback HTTP. Keep it running through statement verification.

```bash
export SESSION="$PWD/.local/ops/participant-01"
install -d -m 700 "$SESSION"
anvil --host 127.0.0.1 --port 8545 --chain-id 31337 --hardfork cancun \
  --ipc "$SESSION/node.ipc" --mnemonic-random 12 --quiet --no-cors >/dev/null
```

In terminal two, collect **public disposable addresses only**. Replace the six placeholders in this private file before preparation. Each role must have a distinct address outside Anvil’s unlocked accounts. Participants choose and operate their own extension wallets. No recovery phrase, key export or wallet password is part of setup.

```bash
umask 077
export SESSION="$PWD/.local/ops/participant-01"
export IPC="$SESSION/node.ipc" MANIFEST="$SESSION/seed.json"
export PARTICIPANTS="$SESSION/participants.json" JOURNAL="$SESSION/ordinary.json"
cat > "$SESSION/roles.json" <<'JSON'
{"treasury":"<ordinary treasury>","manager":"<manager>","executor":"<executor>",
 "owners":["<owner A>","<owner B>","<owner C>"]}
JSON
vi "$SESSION/roles.json"
make safe-draft-local
python3 -B scripts/ops/participantRehearsal.py prepare "$SESSION"
make wallet-lifecycle
```

Run `make safe-draft-local` once. Preparation funds each participant wallet to at least 1 disposable ETH for gas and each rehearsal treasury to at least 2,000 mock A and 2,100 mock B. It prints the verified **participant Safe**. Running preparation again with the completed record checks the same setup without minting or sending again. Local block time advances one second per transaction block; the named cooldown control can mine one later block. This gives people time to inspect signatures without consuming the short C1 period in wall-clock time.

Open the printed URL in each participant’s own extension-enabled browser profile. For example, from a graphical Linux session run `python3 -m webbrowser -t 'http://127.0.0.1:4174/wallet?lifecycle'`. From WSL use `explorer.exe 'http://127.0.0.1:4174/wallet?lifecycle'` with the Windows browser on the same machine. Each participant selects their own profile. Both localhost ports must be reachable from that browser. Keep loopback binding and exact origin checks in place. If a participant cannot attend locally, record the rehearsal as pending for that person.

After the ordinary journey, its exports and verification, stop the operator with Ctrl-C. In the same terminal switch journals and relaunch.

```bash
export JOURNAL="$SESSION/safe.json"
make wallet-lifecycle
```

The other profiles refresh the same URL and reconnect before reviewing. To resume a journey, use its original journal, node, seed and participant record. Use a third terminal with the same `SESSION`, `IPC` and active `JOURNAL` for the guide’s facilitator and verification commands. The time and mock payment controls run only through private IPC and validate the seed, participant Safe, journal identity, run ID, creation receipts, custody and phase. Change controls between participant requests.

After both journeys, save the exports, verification reports and private notes. Stop the operator with Ctrl-C in terminal two, then stop Anvil with Ctrl-C in terminal one. Stopping this disposable node ends access to its in-memory history.

## Run the two journeys

1. **Connect and check identity.** In each browser profile enable one injected extension, select the intended disposable account, and configure chain ID `31337`, currency symbol `ETH`, RPC `http://127.0.0.1:8545`. Open the lifecycle URL printed by the operator, normally `http://127.0.0.1:4174/wallet?lifecycle`. Click **Connect wallet** and **Refresh chain and journal**. Compare the full account address with the private role sheet. Stop and record a blocker if the extension denies historical reads, `anvil_metadata`, typed signing or the reviewed transaction. Keep all network and identity checks enabled.
2. **Create and share.** For the first journey choose **Connected ordinary wallet**. For the second, a Safe owner chooses **Configured 2-of-3 Safe** and checks the proxy against the facilitator’s setup output. Enter the manager address. Click **Start creation review** and follow the five named stages. Review the manager, token addresses, fee, principal, separate budget and duration before confirming. The treasury creates the vault and binds its actual custody. The ordinary treasury or Safe executor creates the escrow, installs the hook and initializes the pair. Capture the *create vault* transaction directly from the submitting wallet. After creation, export the manifest and share the vault address, run ID and current revision with the manager and owners. They open the same local journal in their own profiles and refresh. For a separate read, open `/wallet` and supply the vault and exported manifest.
3. **Sign Safe actions.** For each protected stage, one owner prepares the proposal. Both owners independently compare chain, Safe, target, action, amount, recipient, revision, Safe nonce and digest. On the *same proposal*, each clicks **Sign Safe proposal** in their own profile. Refresh between turns. Alternatively import the second owner’s independently produced detached signature for that digest. Record the signer roles, threshold and digest privately. The executor refreshes after two verified signatures, reviews the envelope, then clicks **Confirm and submit**. Record the outer receipt and the verified Unison outcome separately. A changed nonce or terms hash requires a fresh review.
4. **Consent, fund and activate.** The treasury and manager each read **Full terms for this revision**, compare vault, parties, recipients and terms hash, and independently accept that exact revision. A pre-funding revision clears prior consents. The treasury approves exactly 2,000 A and 2,100 B to the vault. **Fund principal and compensation** routes 2,000 A and 2,000 B to the vault and 100 B to the escrow in one call. Verify both destinations and the consumed allowances. Under **Disposable mock controls**, the ordinary treasury or Safe executor publishes the opening observation. The treasury reviews and activates the 300-second service period.
5. **Adjust and terminate.** Ask the facilitator to run the bounded cooldown control below. The manager refreshes and reviews **Add liquidity**. For the fresh parity mock pool the existing defaults add 1,000,000 liquidity units at ticks −120 to 120 with a 30-second execution window. Check the observed position, input caps, output floors, deadline and returned liquidity. The treasury then terminates before expiry. Compare projected service before close with persisted qualifying seconds and the effective stop. Earned B is the funded budget times qualifying seconds divided by duration, rounded down in base units.
6. **Prove independent recovery.** Between wallet requests, the facilitator blocks the escrow-to-manager mock transfer. The manager reviews **Pay earned compensation** and records the failed simulation and unchanged claimed balance. A failed preview has no mined transaction hash. Keep the fault active while the treasury exits liquidity to the vault and withdraws idle A and B to itself. **Refund unused budget** pays the fixed treasury recipient. Check that earned unpaid B remains reserved in escrow. Export this intermediate statement. The facilitator restores payment, the manager submits the claim, and participants check claimed, reserved, refunded and both vault balances.
7. **Export and verify.** Save the final manifest, isolated-position preview and v2 statement under the private session directory. A second reader uses the creation receipt recorded in step 2 and a trusted archive endpoint to run the verifier below. Record its exit status, differences and assumptions. Use a distinct filename for each saved statement and report. Repeat using a **fresh journal** for the other treasury. Keep the node running through both verifications.

For the facilitator controls, set `JOURNAL` to the active journey and copy its reviewed `runId` from the exported manifest. Run the commands individually at steps 5 and 6.

```bash
read -r -p 'Reviewed agreement run ID: ' RUN_ID
python3 -B scripts/ops/participantRehearsal.py advance "$SESSION" --journal "$JOURNAL" --run-id "$RUN_ID"
python3 -B scripts/ops/participantRehearsal.py block-payment "$SESSION" --journal "$JOURNAL" --run-id "$RUN_ID"
python3 -B scripts/ops/participantRehearsal.py restore-payment "$SESSION" --journal "$JOURNAL" --run-id "$RUN_ID"
```

For each saved statement, the verifier selects the vault, its *creation* block number and canonical hash independently of the statement. Use the hash of the exact observation block for that export. The local IPC reads the same fixture archive through separate verification code. Independent RPC corroboration and finality require separate evidence.

```bash
read -r -p 'Creation transaction from the submitting wallet: ' CREATE_TX
cast receipt --rpc-url "$IPC" "$CREATE_TX"
read -r -p 'Confirmed vault address: ' VAULT
read -r -p 'Creation block number (decimal): ' DEPLOYMENT_BLOCK
DEPLOYMENT_HASH=$(cast block --rpc-url "$IPC" "$DEPLOYMENT_BLOCK" --field hash)
read -r -p 'Recorded observation block number (decimal): ' AS_OF_BLOCK
AS_OF_HASH=$(cast block --rpc-url "$IPC" "$AS_OF_BLOCK" --field hash)
read -r -p 'Path to downloaded statement JSON: ' STATEMENT
UNISON_INVOICE_RPC="$IPC" make verify-invoice CHAIN=31337 VAULT="$VAULT" \
  DEPLOYMENT_BLOCK="$DEPLOYMENT_BLOCK" DEPLOYMENT_HASH="$DEPLOYMENT_HASH" \
  AS_OF_HASH="$AS_OF_HASH" STATEMENT="$STATEMENT"
```

## Private evidence checklist

Copy this section into a private notes file under `$SESSION`. The documented session path is ignored by Git. Use role labels. Keep identifying feedback, wallet/profile screenshots, signed proposals and raw session files outside Git.

- [ ] **Environment** — date, `git rev-parse HEAD`, working-tree changes, OS, browser and extension versions for each profile, Anvil version, chain ID, instance and seed run ID. Record any unsupported RPC method.
- [ ] **Roles** — ordinary treasury, manager, Safe proxy, owner A/B/C and executor addresses. Each participant confirms which wallet they independently controlled. Record who actually signed by role.
- [ ] **For each stage and treasury** — record action, role, vault/run ID, revision/hash, expected amount or state, observation block/hash, transaction hash, canonical receipt block/hash, actual outcome and discrepancies. For a Safe include digest, nonce, signature count, executor, outer status and inner outcome. Mark rejected, simulation-only, ambiguous or skipped steps explicitly.
- [ ] **Accounting** — allowances and destination balances at funding, manager adjustment, stop time, earned/claimed/unpaid at close, principal recovered during failed payment, refund and protected reserve, restored claim and final balances.
- [ ] **Verification** — artifact filenames, independently obtained creation and observation anchors, verifier output/exit status for both statements, archive source and independence limitations.
- [ ] **Usability** — what a participant expected, where they hesitated, exact confusing label or failure, assistance required and whether they finished independently. An observer can record a failure without attributing it to the person.
- [ ] **Evidence classification** — technical reproduction records what ran. Usability feedback records the participant’s experience. Customer demand requires separately obtained buyer evidence about a real need, adoption or willingness to pay. Mark demand unassessed unless such evidence exists.

Use one row per participant attempt in the private copy.

| Journey / step / role | Expected and observed outcome | Revision / Safe digest and nonce | Tx / receipt block and hash | Confusion, assistance or blocker |
| --- | --- | --- | --- | --- |
| | | | | |
