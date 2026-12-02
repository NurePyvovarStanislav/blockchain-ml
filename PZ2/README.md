# PZ2 — DAO voting (Step 6)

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
