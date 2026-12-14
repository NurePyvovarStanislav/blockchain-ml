// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {DAOGovernance as DAO} from "../../src/DAOGovernance.sol";
import {Treasury} from "../../src/Treasury.sol";
import {GovernanceToken} from "../../src/GovernanceToken.sol";
import {DAOCalls, DAOFixture} from "./DAOFixture.sol";

/// @dev Three possible actions. Only valid calls are generated; unexpected reverts fail a run.
/// Snapshots are taken from live balances before the vote. The expected outcome and payment
/// ledger use the generated inputs, never the DAO tallies or Treasury credit getters.
contract DAOActions is DAOCalls {
    uint256 public id;
    uint256 public weightA;
    uint256 public weightB;
    bool public flaggedA;
    bool public flaggedB;
    DAO.State public expectedState;
    uint256 public deposits;
    uint256 public reserved;
    uint256 public collected;

    constructor(DAO dao_, GovernanceToken token_, Treasury vault_) {
        dao = dao_;
        token = token_;
        vault = vault_;
        _open();
    }

    function _open() private {
        weightA = token.balanceOf(ALICE);
        weightB = token.balanceOf(BOB);
        flaggedA = false;
        flaggedB = false;
        vm.roll(vm.getBlockNumber() + 1);
        id = _propose();
        expectedState = DAO.State.Commit;
    }

    function moveTokens(bool fromAlice, uint256 seed) external {
        address from = fromAlice ? ALICE : BOB;
        address to = fromAlice ? BOB : ALICE;
        if (token.balanceOf(from) == 1) (from, to) = (to, from);
        // Both voters must retain at least one base unit for the next proposal.
        uint256 amount = 1 + seed % (token.balanceOf(from) - 1);
        vm.prank(from);
        require(token.transfer(to, amount), "DGT transfer");
    }

    function advance(bool markAlice, bool markBob) external {
        if (expectedState == DAO.State.Commit) {
            _vote(id);
            expectedState = DAO.State.AwaitingAnalysis;
        } else if (expectedState == DAO.State.AwaitingAnalysis) {
            _analyze(markAlice, markBob);
        } else if (expectedState == DAO.State.Queued) {
            vm.warp(dao.getProposal(id).readyAt);
            dao.execute(id);
            reserved += AMOUNT;
            expectedState = DAO.State.Executed;
        } else {
            _open();
        }
    }

    function _analyze(bool markAlice, bool markBob) private {
        flaggedA = markAlice;
        flaggedB = markBob;
        uint256 count = (markAlice ? 1 : 0) + (markBob ? 1 : 0);
        bytes32 digest = _seed(id, count);
        if (markAlice) digest = keccak256(abi.encode(digest, ALICE, GROUP));
        if (markBob) digest = keccak256(abi.encode(digest, BOB, GROUP));
        _start(id, digest, count);
        if (markAlice) _mark(id, ALICE, GROUP);
        if (markBob) _mark(id, BOB, GROUP);
        _complete(id);
        dao.finalize(id);

        uint256 yes = markAlice ? weightA / 4 : weightA;
        uint256 no = markBob ? weightB / 4 : weightB;
        bool pass = yes + no >= 200 ether && yes > no;
        expectedState = pass ? DAO.State.Queued : DAO.State.Rejected;
    }

    function depositOrClaim(uint96 seed) external {
        if (reserved > collected) {
            vm.prank(RECIPIENT);
            vault.claim();
            collected = reserved;
        } else {
            uint256 amount = 1 + uint256(seed) % 0.1 ether;
            deposits += amount;
            vault.deposit{value: amount}();
        }
    }
}

contract DAOInvariantTest is DAOFixture {
    DAOActions internal actions;
    uint256 internal constant INITIAL_ETH = 10 ether;

    function setUp() public override {
        super.setUp();
        vault.deposit{value: INITIAL_ETH - 1 ether}();
        actions = new DAOActions(dao, token, vault);
        vm.deal(address(actions), 10 ether);
        targetContract(address(actions));
    }

    function invariant_SupplyAndVotingSnapshotArePreserved() public view {
        uint256 id = actions.id();
        uint256 live = token.balanceOf(ALICE) + token.balanceOf(BOB) + token.balanceOf(address(this));
        assertEq(token.totalSupply(), 1000 ether);
        assertEq(live, 1000 ether);
        assertEq(dao.votingWeight(id, ALICE), actions.weightA());
        assertEq(dao.votingWeight(id, BOB), actions.weightB());
        assertEq(dao.getProposal(id).quorum, 200 ether);
    }

    function invariant_RegistryTalliesAndOutcomeAgree() public view {
        uint256 id = actions.id();
        DAO.Proposal memory p = dao.getProposal(id);
        bool voted = actions.expectedState() != DAO.State.Commit;
        uint256 yes = voted ? actions.weightA() : 0;
        uint256 no = voted ? actions.weightB() : 0;
        bool a = actions.flaggedA();
        bool b = actions.flaggedB();
        assertEq(uint256(dao.state(id)), uint256(actions.expectedState()));
        assertEq(p.revealedCount, voted ? 2 : 0);
        assertEq(p.rawFor, yes);
        assertEq(p.rawAgainst, no);
        assertEq(registry.getGroup(id, ALICE), a ? GROUP : bytes32(0));
        assertEq(registry.getGroup(id, BOB), b ? GROUP : bytes32(0));
        assertEq(p.analysis.appliedCount, (a ? 1 : 0) + (b ? 1 : 0));
        assertEq(p.adjustedFor, a ? yes / 4 : yes);
        assertEq(p.adjustedAgainst, b ? no / 4 : no);
    }

    function invariant_OnlyExecutedPaymentsBecomeCredits() public view {
        uint256 due = actions.reserved() - actions.collected();
        assertEq(vault.reservedProposal(actions.id()), actions.expectedState() == DAO.State.Executed);
        assertEq(vault.claimable(RECIPIENT), due);
        assertEq(vault.totalClaimable(), due);
        assertLe(due, address(vault).balance);
        assertEq(RECIPIENT.balance, actions.collected());
        assertEq(address(vault).balance + actions.collected(), INITIAL_ETH + actions.deposits());
        assertEq(vault.availableBalance() + due, address(vault).balance);
    }
}
