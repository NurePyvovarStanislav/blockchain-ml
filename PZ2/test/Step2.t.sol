// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Test} from "forge-std/Test.sol";
import {GovernanceToken} from "../src/GovernanceToken.sol";
import {DAOGovernance} from "../src/DAOGovernance.sol";
import {Treasury} from "../src/Treasury.sol";
import {IAccessControl} from "@openzeppelin/contracts/access/IAccessControl.sol";

contract Step2Test is Test {
    GovernanceToken token;
    Treasury treasury;
    DAOGovernance dao;
    address alice = address(0xA11CE);
    address bob = address(0xB0B);
    address recipient = address(0xCAFE);
    bytes32 saltA = keccak256("test-only-alice");
    bytes32 saltB = keccak256("test-only-bob");

    function setUp() public {
        vm.roll(100);
        vm.warp(1000);
        token = new GovernanceToken(address(this), 1000 ether);
        treasury = new Treasury(address(this), address(this));
        dao = new DAOGovernance(token, treasury, address(this), address(this), address(this), 60, 60, 60);
        treasury.bindGovernance(address(dao));
        token.transfer(alice, 600 ether);
        token.transfer(bob, 400 ether);
        vm.deal(address(this), 2 ether);
        treasury.deposit{value: 1 ether}();
        vm.roll(101);
    }

    function _propose() internal returns (uint256) {
        return dao.propose(recipient, 0.1 ether, "Fund project");
    }

    function _commit(uint256 id, address voter, bool support, bytes32 salt) internal {
        bytes32 h = dao.commitmentHash(id, voter, support, salt);
        vm.prank(voter);
        dao.commitVote(id, h);
    }

    function testSnapshotSurvivesTransfer() public {
        uint256 id = _propose();
        vm.prank(alice);
        token.transfer(bob, 200 ether);
        assertEq(token.balanceOf(alice), 400 ether);
        assertEq(dao.votingWeight(id, alice), 600 ether);
        assertEq(dao.votingWeight(id, bob), 400 ether);
        assertEq(token.totalSupplyAt(100), 1000 ether);
        assertEq(dao.getProposal(id).quorum, 200 ether);
    }

    function testFullLifecycle() public {
        uint256 id = _propose();
        _commit(id, alice, true, saltA);
        _commit(id, bob, false, saltB);
        DAOGovernance.Proposal memory p = dao.getProposal(id);
        vm.warp(p.commitEnd);
        vm.prank(alice);
        dao.revealVote(id, true, saltA);
        vm.prank(bob);
        dao.revealVote(id, false, saltB);
        vm.warp(p.revealEnd);
        dao.finalize(id);
        assertEq(uint256(dao.state(id)), uint256(DAOGovernance.State.Queued));
        p = dao.getProposal(id);
        assertEq(p.forVotes, 600 ether);
        assertEq(p.againstVotes, 400 ether);
        vm.expectRevert(abi.encodeWithSelector(DAOGovernance.TimelockActive.selector, p.readyAt));
        dao.execute(id);
        vm.warp(p.readyAt);
        dao.execute(id);
        assertEq(uint256(dao.state(id)), uint256(DAOGovernance.State.Executed));
        assertEq(treasury.claimable(recipient), 0.1 ether);
        assertEq(treasury.availableBalance(), 0.9 ether);
        uint256 beforeBalance = recipient.balance;
        vm.prank(recipient);
        treasury.claim();
        assertEq(recipient.balance - beforeBalance, 0.1 ether);
        assertEq(treasury.totalClaimable(), 0);
    }

    function testDuplicateAndWrongSaltRejected() public {
        uint256 id = _propose();
        _commit(id, alice, true, saltA);
        bytes32 h = dao.commitmentHash(id, alice, true, saltA);
        vm.prank(alice);
        vm.expectRevert(DAOGovernance.AlreadyCommitted.selector);
        dao.commitVote(id, h);
        vm.warp(dao.getProposal(id).commitEnd);
        vm.prank(alice);
        vm.expectRevert(DAOGovernance.CommitmentMismatch.selector);
        dao.revealVote(id, false, saltA);
        vm.prank(alice);
        dao.revealVote(id, true, saltA);
        vm.prank(alice);
        vm.expectRevert(DAOGovernance.AlreadyRevealed.selector);
        dao.revealVote(id, true, saltA);
    }

    function testQuorumNotReached() public {
        uint256 id = _propose();
        _commit(id, alice, true, saltA); // not revealed: no participation
        vm.warp(dao.getProposal(id).revealEnd);
        dao.finalize(id);
        assertEq(uint256(dao.state(id)), uint256(DAOGovernance.State.Rejected));
    }

    function testAccessAndPause() public {
        bytes32 role = dao.PROPOSER_ROLE();
        vm.prank(bob);
        vm.expectRevert(abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, bob, role));
        dao.propose(recipient, 1, "Unauthorized");
        dao.pause();
        vm.expectRevert(bytes4(keccak256("EnforcedPause()")));
        dao.propose(recipient, 1, "Paused");
        dao.unpause();
        assertEq(_propose(), 1);
    }

    function testPagination() public {
        _propose();
        _propose();
        assertEq(dao.getProposals(0, 1).length, 1);
        assertEq(dao.getProposals(1, 50).length, 1);
        assertEq(dao.getProposals(2, 50).length, 0);
        vm.expectRevert(DAOGovernance.InvalidPageSize.selector);
        dao.getProposals(0, 51);
    }
}
