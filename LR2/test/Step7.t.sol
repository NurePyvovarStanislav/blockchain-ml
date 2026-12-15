// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {DAOGovernance as DAO} from "../src/DAOGovernance.sol";
import {GovernanceToken} from "../src/GovernanceToken.sol";
import {Treasury} from "../src/Treasury.sol";
import {SybilRegistry} from "../src/SybilRegistry.sol";
import {DAOFixture} from "./step5/DAOFixture.sol";

/// @notice Regression tests for the private storage layout and the cached batch digest.
contract LR2Step7Test is DAOFixture {
    function testMaximumDgtBalanceKeepsFullWeightAndVoteFlags() public {
        uint256 maxWeight = type(uint208).max;
        token = new GovernanceToken(ALICE, maxWeight);
        vault = new Treasury(address(this), PAUSER);
        registry = new SybilRegistry(address(this));
        dao = _deploy(registry, ORACLE, 60);
        vault.bindGovernance(address(dao));
        registry.bindGovernance(address(dao));
        registry.registerModel(VERSION, sha256("artifact"));
        registry.setActiveModelVersion(VERSION);
        vm.roll(block.number + 1);
        uint256 id = _propose();
        _commit(id, ALICE, true, "max");
        DAO.Ballot memory beforeReveal = dao.getBallot(id, ALICE);
        assertFalse(beforeReveal.revealed);
        assertFalse(beforeReveal.support);
        assertEq(beforeReveal.weight, 0);
        vm.warp(dao.getProposal(id).commitEnd);
        _reveal(id, ALICE, true, "max");
        DAO.Ballot memory afterReveal = dao.getBallot(id, ALICE);
        assertEq(afterReveal.commitment, beforeReveal.commitment);
        assertTrue(afterReveal.revealed && afterReveal.support);
        assertEq(afterReveal.weight, maxWeight);
        assertEq(dao.getProposal(id).rawFor, maxWeight);
    }

    function testProposalFieldsSurviveFinalizationAndExecution() public {
        uint256 id = _voted();
        DAO.Proposal memory initial = dao.getProposal(id);
        assertEq(initial.proposer, PROPOSER);
        assertEq(initial.analysisEnd, initial.revealEnd + 120);
        _noMarks(id);
        dao.finalize(id);
        vm.warp(dao.getProposal(id).readyAt);
        dao.execute(id);
        DAO.Proposal memory done = dao.getProposal(id);
        assertEq(done.proposer, initial.proposer);
        assertEq(done.analysisEnd, initial.analysisEnd);
        assertEq(done.recipient, RECIPIENT);
        assertEq(done.readyAt, initial.revealEnd + 60);
        assertEq(uint256(done.outcome), uint256(DAO.State.Executed));
    }

    function testDigestAndBothSidesAgreeForOneOrTwoBatches() public {
        uint256 id = _voted();
        bytes32 first = keccak256(abi.encode(_seed(id, 2), ALICE, GROUP));
        bytes32 second = keccak256(abi.encode(first, BOB, bytes32("group-B")));
        _start(id, second, 2);
        uint256 snap = vm.snapshotState();
        _mark(id, ALICE, GROUP);
        assertEq(dao.getProposal(id).analysis.rollingHash, first);
        _mark(id, BOB, "group-B");
        _complete(id);
        DAO.Proposal memory split = dao.getProposal(id);
        assertEq(split.adjustedFor, 100 ether);
        assertEq(split.adjustedAgainst, 30 ether);
        assertTrue(vm.revertToState(snap));
        address[] memory voters = new address[](2);
        bytes32[] memory groups = new bytes32[](2);
        voters[0] = ALICE;
        voters[1] = BOB;
        groups[0] = GROUP;
        groups[1] = "group-B";
        vm.prank(ORACLE);
        dao.submitMarks(id, voters, groups);
        _complete(id);
        assertEq(keccak256(abi.encode(dao.getProposal(id))), keccak256(abi.encode(split)));
        assertEq(registry.getGroup(id, ALICE), GROUP);
        assertEq(registry.getGroup(id, BOB), bytes32("group-B"));
    }
}
