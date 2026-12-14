// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {DAOGovernance as DAO} from "../../src/DAOGovernance.sol";
import {Treasury} from "../../src/Treasury.sol";
import {DAOFixture} from "./DAOFixture.sol";

contract SettlementTest is DAOFixture {
    function _onlyYes(address voter) internal returns (uint256 id) {
        id = _propose();
        _commit(id, voter, true, "only");
        vm.warp(dao.getProposal(id).commitEnd);
        _reveal(id, voter, true, "only");
        vm.warp(dao.getProposal(id).revealEnd);
        _noMarks(id);
        dao.finalize(id);
    }

    function testOneBaseUnitDecidesQuorum() public {
        address exact = address(0xE001);
        address below = address(0xE002);
        assertTrue(token.transfer(exact, 200 ether));
        assertTrue(token.transfer(below, 200 ether - 1));
        vm.roll(102);
        uint256 lost = _onlyYes(below);
        uint256 won = _onlyYes(exact);
        assertEq(dao.getProposal(lost).quorum, 200 ether);
        assertEq(dao.getProposal(lost).adjustedFor, 200 ether - 1);
        assertEq(uint256(dao.state(lost)), uint256(DAO.State.Rejected));
        assertEq(dao.getProposal(won).adjustedFor, 200 ether);
        assertEq(uint256(dao.state(won)), uint256(DAO.State.Queued));
    }

    function testTieAboveQuorumIsRejectedAndCannotExecute() public {
        vm.prank(ALICE);
        assertTrue(token.transfer(BOB, 140 ether));
        vm.roll(102);
        uint256 id = _voted(); // 260 DGT each, quorum 200 DGT.
        _noMarks(id);
        vm.expectEmit(address(dao));
        emit DAO.ProposalFinalized(id, false, 260 ether, 260 ether, 0);
        dao.finalize(id);
        assertEq(dao.getProposal(id).readyAt, 0);
        _wrong(DAO.State.Queued, DAO.State.Rejected);
        dao.execute(id);
        assertFalse(vault.reservedProposal(id));
    }

    function testTimelockAndPaymentEventsAtExactReadyTime() public {
        uint256 id = _voted();
        _noMarks(id);
        uint256 ready = vm.getBlockTimestamp() + 60;
        vm.expectEmit(address(dao));
        emit DAO.ProposalFinalized(id, true, 400 ether, 120 ether, ready);
        dao.finalize(id);
        _wrong(DAO.State.AwaitingFinalization, DAO.State.Queued);
        dao.finalize(id);
        vm.warp(ready - 1);
        vm.expectRevert(abi.encodeWithSelector(DAO.TimelockActive.selector, ready));
        dao.execute(id);
        assertFalse(vault.reservedProposal(id));
        vm.warp(ready);
        vm.expectEmit(address(dao));
        emit DAO.ProposalExecuted(id, RECIPIENT, AMOUNT);
        vm.expectEmit(address(vault));
        emit Treasury.PaymentReserved(id, RECIPIENT, AMOUNT);
        dao.execute(id);
        assertEq(RECIPIENT.balance, 0);
        assertEq(vault.claimable(RECIPIENT), AMOUNT);
        vm.expectEmit(address(vault));
        emit Treasury.PaymentClaimed(RECIPIENT, AMOUNT);
        vm.prank(RECIPIENT);
        vault.claim();
        assertEq(RECIPIENT.balance, AMOUNT);
        assertEq(address(vault).balance, 0.9 ether);
        assertEq(vault.totalClaimable(), 0);
    }

    function testInsufficientFundsRollBackExecutionAndAllowRetry() public {
        vm.prank(PROPOSER);
        uint256 id = dao.propose(RECIPIENT, 1 ether + 1, "larger grant");
        _vote(id);
        _noMarks(id);
        dao.finalize(id);
        vm.warp(dao.getProposal(id).readyAt);
        vm.expectRevert(abi.encodeWithSelector(Treasury.InsufficientAvailable.selector, 1 ether, 1 ether + 1));
        dao.execute(id);
        assertEq(uint256(dao.state(id)), uint256(DAO.State.Queued));
        assertFalse(vault.reservedProposal(id));
        assertEq(vault.totalClaimable(), 0);
        vault.deposit{value: 1}();
        dao.execute(id);
        assertEq(uint256(dao.state(id)), uint256(DAO.State.Executed));
        assertEq(vault.claimable(RECIPIENT), 1 ether + 1);
        assertEq(vault.availableBalance(), 0);
    }

    function testPauseStopsMarksAndExecutionButAllowsFinalization() public {
        uint256 id = _voted();
        _start(id, keccak256(abi.encode(_seed(id, 1), BOB, GROUP)), 1);
        vm.prank(PAUSER);
        dao.pause();
        vm.expectRevert(Pausable.EnforcedPause.selector);
        _propose();
        vm.expectRevert(Pausable.EnforcedPause.selector);
        _mark(id, BOB, GROUP);
        vm.expectRevert(Pausable.EnforcedPause.selector);
        _complete(id);
        vm.prank(PAUSER);
        dao.unpause();
        _mark(id, BOB, GROUP);
        _complete(id);
        vm.prank(PAUSER);
        dao.pause();
        dao.finalize(id);
        vm.warp(dao.getProposal(id).readyAt);
        vm.expectRevert(Pausable.EnforcedPause.selector);
        dao.execute(id);
        assertEq(uint256(dao.state(id)), uint256(DAO.State.Queued));
        vm.prank(PAUSER);
        dao.unpause();
        dao.execute(id);
        assertEq(vault.claimable(RECIPIENT), AMOUNT);
    }
}
