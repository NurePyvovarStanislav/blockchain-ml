# PZ2 — DAO voting (Step 3)

Solidity 0.8.28, OpenZeppelin Contracts 5.2.0, Foundry. Install from the PZ2 directory in PowerShell:

```powershell
npm install
forge install foundry-rs/forge-std@v1.9.7 --no-git
forge build
forge test -vv
```

Keep the generated package-lock.json in Git. Do not commit node_modules, lib, cache, out, .env or keys. No Sepolia transactions are required for Steps 2–3. Step 2 compiled successfully and all six initial tests passed on the student’s machine. Step 3 adds six monetary tests in Step3.t.sol; run the complete suite with forge test -vv.

## Design
- Deploy GovernanceToken(initialHolder, initialSupply), Treasury(admin, pauser), then DAOGovernance(token, treasury, admin, proposer, pauser, commitSeconds, revealSeconds, delaySeconds); bind Treasury once to the actual DAO address. All durations positive, at most 365 days. Wait until the token distribution is in a previous block before proposing.
- Fixed ERC20 supply, historical actual balances at block.number - 1. Quorum ceil(20% of historical total supply). No delegations. Supply and transfer amounts use token base units; ETH amounts use wei.
- Commitment = keccak256(abi.encode(chainId, governanceAddress, proposalId, voter, support, salt)). Generate salt cryptographically locally and save until reveal; never send it as a commit transaction or use a public RPC to compute the secret. Test salts are deterministic solely for tests.
- Commit [creation, commitEnd), Reveal [commitEnd, revealEnd), finalize >= revealEnd. Queued after successful finalization; execute >= readyAt. State() gives effective phase; getProposal().outcome is a stored outcome, not a current time-based phase.
- execute reserves ETH, claim transfers ETH. Insufficient funds or pause reverts the complete execution, preserving Queued. Treasury has no admin withdrawal. Pause governance propose/execute and treasury reserve/claim independently; votes/finalize continue. Funding remains available. Deposits of zero ETH are rejected.
- getProposals(offset, limit) has zero-based offset and limit 1..50; id = offset + index + 1.
- ML integration not implemented; future lab version can add oracle stage before finalization and redeploy. No proxy.

Step 3: monetary tests (multiple recipients, reverting recipients, insufficient funds, pause, repeat execution), checks-effects-interactions, explicit zero-address check, events before external calls. Step 4: isolated vulnerable fixture and attack. Step 5: full suite and coverage. Do not deploy on mainnet.

## Step 3 validation

```powershell
forge build
forge test --match-contract Step3Test -vv
forge test -vv
```

The Treasury invariant is totalClaimable <= address(treasury).balance, and availableBalance = balance - totalClaimable. Reservation increases the liability without moving ETH; claim decreases both the liability and actual balance, leaving availableBalance unchanged. Each beneficiary withdraws independently. A recipient reverting on ETH cannot block other recipients. The initial admin must verify the intended DAO address before one-time bind; code existence alone is not authentication. Events are emitted before external calls and rolled back if the transaction reverts. Time-based deadlines and uncapped call remain deliberate design choices; final static analysis is Step 6.
