# PZ2 — DAO voting (Step 8)

Solidity 0.8.28, OpenZeppelin Contracts 5.2.0, Foundry. Install from the PZ2 directory in PowerShell:

```powershell
npm install
forge install foundry-rs/forge-std@v1.9.7 --no-git
forge build
forge test -vv
```

Keep the generated package-lock.json in Git. Do not commit node_modules, lib, cache, out, .env or keys. No Sepolia transactions are required for Steps 2–5. Step 2 compiled successfully and all six initial tests passed on the student’s machine. Step 3 adds six monetary tests in Step3.t.sol; run the complete suite with forge test -vv.

## Design
- Deploy GovernanceToken(initialHolder, initialSupply), Treasury(admin, pauser), then DAOGovernance(token, treasury, admin, proposer, pauser, commitSeconds, revealSeconds, delaySeconds); bind Treasury once to the actual DAO address. All durations positive, at most 365 days. Wait until the token distribution is in a previous block before proposing.
- Fixed ERC20 supply, historical actual balances at block.number - 1. Quorum ceil(20% of historical total supply). No delegations. Supply and transfer amounts use token base units; ETH amounts use wei.
- Commitment = keccak256(abi.encode(chainId, governanceAddress, proposalId, voter, support, salt)). Generate salt cryptographically locally and save until reveal; never send it as a commit transaction or use a public RPC to compute the secret. Test salts are deterministic solely for tests.
- Commit [creation, commitEnd), Reveal [commitEnd, revealEnd), finalize >= revealEnd. Queued after successful finalization; execute >= readyAt. State() gives effective phase; getProposal().outcome is a stored outcome, not a current time-based phase.
- execute reserves ETH, claim transfers ETH. Insufficient funds or pause reverts the complete execution, preserving Queued. Treasury has no admin withdrawal. Pause governance propose/execute and treasury reserve/claim independently; votes/finalize continue. Funding remains available. Deposits of zero ETH are rejected.
- getProposals(offset, limit) has zero-based offset and limit 1..50; id = offset + index + 1.
- ML integration not implemented; future lab version can add oracle stage before finalization and redeploy. No proxy.

Step 3: monetary tests (multiple recipients, reverting recipients, insufficient funds, pause, repeat execution), checks-effects-interactions, explicit zero-address check, events before external calls. Step 4: isolated comparison of intentionally vulnerable, CEI-only and protected implementations. Step 5: full suite, coverage, fuzz and stateful invariant tests. Do not deploy on mainnet.

## Step 3 validation

```powershell
forge build
forge test --match-contract Step3Test -vv
forge test -vv
```

The Treasury invariant is totalClaimable <= address(treasury).balance, and availableBalance = balance - totalClaimable. Reservation increases the liability without moving ETH; claim decreases both the liability and actual balance, leaving availableBalance unchanged. Each beneficiary withdraws independently. A recipient reverting on ETH cannot block other recipients. The initial admin must verify the intended DAO address before one-time bind; code existence alone is not authentication. Events are emitted before external calls and rolled back if the transaction reverts. Time-based deadlines and uncapped call remain deliberate design choices; final static analysis is Step 6.


## Step 5 validation

All 15 tests from Steps 2–4 remain unchanged. Step5.t.sol adds 12 deterministic tests and
2 fuzz tests. Step5Invariant.t.sol adds 1 stateful invariant test (30 tests in total).

```powershell
forge test --match-contract Step5Test -vv
forge test --match-contract Step5InvariantTest -vv
forge test -vv
forge coverage --exclude-tests --report summary --report lcov
```

The coverage report measures production Solidity sources, not test helpers or OpenZeppelin
library internals. All test suites still execute. The LCOV file (`lcov.info`) is generated
locally and need not be committed. If an older Forge release lacks `--exclude-tests`, use
`--no-match-coverage "^test/"` instead. Coverage percentages can vary between Forge versions.

Verification with Forge 1.5.1 and Solidity 0.8.28: 30 passed, 0 failed, 0 skipped.
Production source coverage: 152/152 lines, 228/228 statements, 37/37 branches,
33/33 functions (100% in the reported metrics).

The new unit tests check invalid configurations and inputs, historical lookups, absent
proposals, event arguments, deadlines at t-1/t/t+1, quorum rounding, ties, role and
pause restrictions, and ERC-20 operations. Fuzz runs vary transfer and payment amounts
(256 cases for each property). The invariant test uses the actual Treasury with a
test-only authorized governance handler; it runs 128 sequences of 32 calls to
deposit, reserve or claim. It checks totalClaimable <= balance, the sum of three
tracked liabilities equals totalClaimable, and availableBalance + totalClaimable == balance.
Unavailable operations are skipped by the handler; unexpected reverts fail the test.
The invariant test models a finite set of three beneficiaries; it is not a proof for all
possible states. Neither fuzzing nor 100% reported coverage replaces a security audit.


## Step 6 — gas and static analysis

Use the same Solidity 0.8.28, Cancun, optimizer=200 and dependency versions as Step 5.
No public transaction selectors or Proposal tuple field types/order are changed.
The private storage layout is changed: deploy fresh contracts, never upgrade existing storage in place.

- DAOGovernance: internal StoredProposal packs snapshotBlock (48 bits), three uint64 timestamps
  and outcome (8 bits) in one slot. SafeCast prevents silent truncation. Public Proposal and
  getProposals results remain unchanged. The timestamp range is now bounded by uint64.
- Treasury: OpenZeppelin BitMaps stores 256 reservation flags per storage word. Getter
  reservedProposal(uint256) remains available. First reservation in a word may cost about the same
  or more; subsequent reservations in the same word are expected to benefit. The payment checks,
  CEI, nonReentrant, pull payments and event signatures stay intact.
- Step6Gas.t.sol adds one controlled lifecycle test and one bitmap boundary regression test;
  expected suite count: 32 (30 previous + 2). No claim of verified execution until a local run.

From PZ2 in PowerShell (the existing dependencies must be installed):

```powershell
python step6/measure.py
forge coverage --exclude-tests --report summary --report lcov
python -m pip install slither-analyzer
python step6/analyze.py
```

measure.py copies src/test/lib/node_modules and config into a temporary project. It runs three
variants with identical benchmark inputs: before (exact Step 5 source snapshots), packing-only,
and after (both changes); then runs full gas reports for baseline and final. It does not alter the
working tree or use .env, keys, RPC, or Sepolia. If a command fails it stops instead of presenting
fake values. Gasleft differences include call/ABI overhead and describe a controlled lifecycle
within one test transaction, not independent cold on-chain receipts. Compare the complete Forge
reports as well; state-changing calls, views, deployments and nested calls have different costs.

Results in step6/results/: gas-before/packing/after.txt, full-before/after.txt,
gas-summary.csv (ranked by baseline mean), gas-comparison.csv (individual samples),
functions-before/after.csv (if Forge table parsing succeeds), slither.txt, slither.json,
slither-review.md and tool version files. Document the actual top two, savings and every Slither
finding, not guesses. If the ranking or savings differ from the hypothesis, reassess before Step 7.
If Slither returns a nonzero code with successful JSON, findings may exist; an absent/failed JSON
is not a clean scan. The manual review is provisional until actual results are checked.

Known design constraints: timestamp is used for phase boundaries, not randomness; inclusion may
be delayed. claim uses checked call after state update and emits before the external call;
receiver-specific failure reverts that payout. Governance binding must be verified at deployment.
Pagination is bounded to 50 and descriptions to 256 bytes. This is a testnet learning project,
not an audited production DAO. Sybil detection is out of scope until the laboratory extension.


## Step 7 — deployment and verification

No production contracts or tests are changed in this step. Use the same compiler, dependency
versions and optimizer settings as Step 6. Run all commands from PZ2 (PowerShell).
`script/Deploy.s.sol` deploys GovernanceToken, Treasury and DAOGovernance, binds the treasury,
allocates voting tokens to a second account and funds the treasury. The deployer receives the
admin, proposer and pauser roles. The script accepts public configuration from environment
variables and only permits chain IDs 31337 and 11155111. Foundry handles signing; the script
does not read a private key or password. `step7/deployment.py` checks all six actual receipts,
contract code and initial state, and writes a public JSON manifest; it never signs or deploys.

### A. Local Anvil

Start a separate terminal and leave the node running:

```powershell
anvil --host 127.0.0.1 --port 8545 --chain-id 31337
```

In the project terminal, use the first two public addresses printed by a fresh default Anvil.
The two well-known addresses below are **local-only**, not Sepolia accounts.

```powershell
$env:ETH_RPC_URL = "http://127.0.0.1:8545"
$env:DEPLOYER_ADDRESS = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
$env:VOTER_ADDRESS = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
$env:INITIAL_SUPPLY = "1000000000000000000000"
$env:VOTER_TOKENS = "400000000000000000000"
$env:COMMIT_SECONDS = "60"
$env:REVEAL_SECONDS = "60"
$env:TIMELOCK_SECONDS = "60"
$env:TREASURY_WEI = "1000000000000000"
forge build
forge script script/Deploy.s.sol:Deploy --rpc-url $env:ETH_RPC_URL --sender $env:DEPLOYER_ADDRESS --unlocked --broadcast --slow
python step7/deployment.py 31337
```

Only proceed if Forge reports successful on-chain execution and the Python checks pass.
Save screenshots of the deployment and the final state. `deployments/31337.json` is the
actual public deployment manifest, not a static hardcoded address file. Restarting Anvil
without state persistence resets the chain; in that case, deploy again and regenerate the manifest.
The default test mnemonic/private keys are public; never fund or use those accounts on Sepolia.

### B. Sepolia

Use two distinct test-only wallet addresses under your control, e.g. separate Rabby
test accounts. The deployer needs enough Sepolia ETH for gas plus the configured treasury
deposit; the second voter can receive tokens without gas but will need test ETH to vote later.
Do not use a wallet holding real assets. Never share a private key, seed phrase or keystore password.
Import the deployer's test-only private key into Foundry's encrypted local keystore once
using the hidden prompt (not a command argument, not .env):

```powershell
cast wallet import pz2-sepolia --interactive
cast wallet address --account pz2-sepolia
```

Use the RPC HTTPS endpoint for Sepolia from your RPC provider and the public addresses:
```powershell
$env:ETH_RPC_URL = Read-Host "Sepolia RPC URL"
$env:DEPLOYER_ADDRESS = Read-Host "Sepolia deployer public address (keystore)"
$env:VOTER_ADDRESS = Read-Host "Second Sepolia voter public address"
$env:INITIAL_SUPPLY = "1000000000000000000000"
$env:VOTER_TOKENS = "400000000000000000000"
$env:COMMIT_SECONDS = "180"
$env:REVEAL_SECONDS = "180"
$env:TIMELOCK_SECONDS = "60"
$env:TREASURY_WEI = "1000000000000000"
cast chain-id --rpc-url $env:ETH_RPC_URL
cast balance $env:DEPLOYER_ADDRESS --ether --rpc-url $env:ETH_RPC_URL
forge script script/Deploy.s.sol:Deploy --rpc-url $env:ETH_RPC_URL --sender $env:DEPLOYER_ADDRESS
```

The chain ID MUST be 11155111. The last command simulates without sending transactions;
check the printed estimated gas cost plus the treasury deposit against the test ETH balance.
Adjust TREASURY_WEI if needed (positive wei amount); do not reduce voting durations
below a practical testnet voting window. When ready, broadcast ONCE:

```powershell
forge script script/Deploy.s.sol:Deploy --rpc-url $env:ETH_RPC_URL --sender $env:DEPLOYER_ADDRESS --account pz2-sepolia --broadcast --slow
python step7/deployment.py 11155111
```

Confirm the six transactions, save the JSON and screenshot. If the broadcast is only
partially completed, stop and inspect the existing receipts; do not blindly redeploy.
The checker reads the state at the last deployment block, so it verifies initial setup
rather than a balance that may have changed during later voting. If your RPC does not
serve that block, retry promptly or use an endpoint that can read historical state.

### C. Verify all three existing Sepolia contracts

Create an Etherscan API key in your own account. Keep it out of Git and screenshots.
The verification requires the same compiler configuration and exact source code used for deployment.

```powershell
$env:ETHERSCAN_API_KEY = Read-Host "Etherscan API key"
python step7/deployment.py 11155111 --verify
```

The helper uses the recorded constructor arguments with `cast abi-encode` and
`forge verify-contract --chain 11155111 --watch`. It does not transmit any new transactions.
Retry the verification command alone if the explorer is temporarily unavailable.
Open each of the three manifest `explorer` URLs and confirm the verified source under
the Contract / Code tab. A generated URL alone is not proof of verification.
Record all three addresses, links, screenshots and actual receipt/fee data in the report.

`deployments/31337.json` and `deployments/11155111.json` are public-only manifests useful
for Step 8. The latter can be committed along with the code after verification. Do not
commit `.env`, keystore files, `broadcast/`, or `cache/`; these may contain sensitive material.

## Step 8 — browser dApp and event indexer

No contract or ABI signatures changed; `dapp/public/abi/*.json` contains the ABI exported
from the compiled Step 6/7 production contracts. This dApp runs locally using Node.js
and ethers.js 6.15.0. It signs only through MetaMask; the server is read-only.
The default network and contract addresses come from `deployments/11155111.json`.

### Launch after a restart (Sepolia)

From the PZ2 directory:

```powershell
cd dapp
npm ci
npm start
```

Open http://127.0.0.1:5173/ and connect MetaMask; use exactly this origin throughout
commit–reveal. The existing Sepolia contracts survive a computer restart. No Forge script,
keystore import, RPC environment variable or Etherscan key is needed for the dApp.
If the browser is on another chain, the interface disables all contract actions and
offers to switch to Sepolia. If an older session has overridden the dApp settings,
set `$env:DAPP_CHAIN_ID = "11155111"` and remove `DAPP_RPC_URL` to use the default RPC.
The local service binds only to 127.0.0.1; stop it with Ctrl+C.

For an optional local run, first start Anvil and deploy again (Step 7) if it was restarted.
In a separate PowerShell in PZ2/dapp:
```powershell
$env:DAPP_CHAIN_ID = "31337"
$env:DAPP_RPC_URL = "http://127.0.0.1:8545"
npm start
```
Only use Anvil's public test keys locally. Never use them on Sepolia or mainnet.
An optional `DAPP_PORT` changes the local web address; do not change origin during voting.

### Demonstrate with two MetaMask test accounts

On Sepolia use the already deployed administrator/proposer (600 DGT) and second voter (400 DGT).
Ensure both accounts are available to the website; select the active account in MetaMask.
Create one proposal to send **0.0001 ETH** to the second account, with a short description.
Use the phase shown by the latest block; each voting phase is 180 s, execution delay 60 s.

1. Administrator: connect, create proposal, choose **За**, submit Commit, confirm in MetaMask.
2. Switch to second account; select the same proposal, choose **Проти**, submit Commit.
   Both transactions must be mined before the Commit deadline.
3. Wait until Reveal. Reveal as second account, then switch back and reveal as administrator;
   both must be mined before the Reveal deadline. The amounts are historical weights (600/400).
4. After Reveal, finalize; expect Queued because 1000 DGT participated, quorum is 200 DGT,
   and 600 > 400. Wait until the execution button becomes available after 60 seconds;
   execute to reserve 0.0001 ETH for the recipient.
5. Switch to the second account, claim the reserved payment. Expected claimable = 0;
   available treasury funds decrease by the payment amount if no other operations occurred.
6. Demonstrate a clear error: try sending more DGT than the current account holds
   (e.g. 5000 DGT). The contract rejects it; the UI decodes ERC20InsufficientBalance.
   Cancel any wallet prompt if the wallet reports a failure rather than approving a reverting tx.

Use screenshots from the real run: network/wallet, proposal, both commitments,
both reveals/tally, finalization, execution/reservation, recipient claim and history/error.
Do not show a private key, API key or unrevealed salt.
The random 32-byte salt and support choice are saved in localStorage *before* asking
for a signature, under chain ID + DAO address + account + proposal ID. Only the
keccak256 commitment is sent during Commit. Keep the same browser profile and URL.
A browser/computer restart preserves localStorage, unless data was cleared or private
browsing was used. Keep a private backup of the salt and choice (the UI supports displaying,
copying and entering them). Do not expose the salt before Reveal.

### Indexer

The Node service uses a read-only JSON-RPC provider (`DAPP_RPC_URL` override is optional).
It reads logs from the minimum deployment transaction block in the selected manifest,
in ranges of up to 500 blocks, and decodes events using the three ABIs.
The cursor and deduplicated logs are saved in `dapp/.index-data/<chainId>.json`
(ignored by Git); an anchor block hash detects a changed chain and triggers a reindex.
The service exposes `GET /api/config` and paginated `GET /api/history?offset=0&limit=10`.
It polls every five seconds. The browser refreshes contract state at a consistent
block and the indexed operation history automatically; errors and incomplete
indexing are visible rather than silently reported as success.
This is a small single-user educational service, not a production indexer.

Optional quick unit tests (no keys needed): `npm test` in dapp.
