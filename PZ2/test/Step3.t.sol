// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Test} from "forge-std/Test.sol";
import {GovernanceToken} from "../src/GovernanceToken.sol";
import {DAOGovernance} from "../src/DAOGovernance.sol";
import {Treasury} from "../src/Treasury.sol";
import {IAccessControl} from "@openzeppelin/contracts/access/IAccessControl.sol";

/// @dev Test-only receiver whose receive hook may deliberately reject ETH.
contract RejectingRecipient {
    bool public accepts;
    function allowEth() external { accepts = true; }
    function withdraw(Treasury treasury) external { treasury.claim(); }
    receive() external payable { if (!accepts) revert(); }
}

/// @notice Financial checks on the real three-contract system.
contract Step3Test is Test {
    GovernanceToken private token;
    Treasury private treasury;
    DAOGovernance private dao;
    address private alice = address(0xA11CE);
    address private bob = address(0xB0B);
    address private voter = address(0xC0FFEE);
    bytes32 private constant SALT = keccak256("step3-test-only");
    bytes4 private constant PAUSED = bytes4(keccak256("EnforcedPause()"));

    event Deposited(address indexed sender, uint256 amount);
    event PaymentReserved(uint256 indexed proposalId, address indexed recipient, uint256 amount);
    event PaymentClaimed(address indexed recipient, uint256 amount);

    function setUp() public {
        vm.roll(100);
        vm.warp(1000);
        token = new GovernanceToken(address(this), 1000 ether);
        treasury = new Treasury(address(this), address(this));
        dao = new DAOGovernance(token, treasury, address(this), address(this), address(this), 60, 60, 60);
        treasury.bindGovernance(address(dao));
        assertTrue(token.transfer(voter, 1000 ether));
        vm.deal(address(this), 3 ether);
        treasury.deposit{value: 1 ether}();
        vm.roll(101);
    }

    /// @dev Submit, vote, finalize and advance through the timelock.
    function _approved(address recipient, uint256 amount) private returns (uint256 id) {
        id = dao.propose(recipient, amount, "Treasury test");
        bytes32 hash = dao.commitmentHash(id, voter, true, SALT);
        vm.prank(voter);
        dao.commitVote(id, hash);
        DAOGovernance.Proposal memory p = dao.getProposal(id);
        vm.warp(p.commitEnd);
        vm.prank(voter);
        dao.revealVote(id, true, SALT);
        vm.warp(p.revealEnd);
        dao.finalize(id);
        vm.warp(dao.getProposal(id).readyAt);
    }

    function _funds(uint256 balance, uint256 reserved, uint256 available) private view {
        assertEq(address(treasury).balance, balance);
        assertEq(treasury.totalClaimable(), reserved);
        assertLe(reserved, balance);
        assertEq(treasury.availableBalance(), available);
        assertEq(reserved + available, balance);
    }

    function testDepositsAndBindingGuards() public {
        assertEq(treasury.governance(), address(dao));
        vm.expectEmit(true, false, false, true, address(treasury));
        emit Deposited(address(this), 0.2 ether);
        treasury.deposit{value: 0.2 ether}();
        vm.expectEmit(true, false, false, true, address(treasury));
        emit Deposited(address(this), 0.1 ether);
        (bool success,) = address(treasury).call{value: 0.1 ether}("");
        assertTrue(success);
        _funds(1.3 ether, 0, 1.3 ether);
        vm.expectRevert(Treasury.ZeroAmount.selector);
        treasury.deposit();
        vm.expectRevert(Treasury.GovernanceAlreadyBound.selector);
        treasury.bindGovernance(address(token));

        Treasury fresh = new Treasury(address(this), address(this));
        vm.expectRevert(Treasury.InvalidAddress.selector);
        fresh.bindGovernance(address(0));
        vm.expectRevert(Treasury.InvalidAddress.selector);
        fresh.bindGovernance(alice);
        bytes32 role = fresh.DEFAULT_ADMIN_ROLE();
        vm.prank(alice);
        vm.expectRevert(abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, alice, role));
        fresh.bindGovernance(address(dao));
        assertEq(fresh.governance(), address(0));
    }

    function testReservationsAndIndependentClaims() public {
        uint256 a = _approved(alice, 0.25 ether);
        uint256 b = _approved(alice, 0.15 ether);
        uint256 c = _approved(bob, 0.3 ether);
        uint256 beforeA = alice.balance;
        uint256 beforeB = bob.balance;
        vm.expectEmit(true, true, false, true, address(treasury));
        emit PaymentReserved(a, alice, 0.25 ether);
        dao.execute(a);
        dao.execute(b);
        dao.execute(c);
        _funds(1 ether, 0.7 ether, 0.3 ether);
        assertEq(treasury.claimable(alice), 0.4 ether);
        assertEq(treasury.claimable(bob), 0.3 ether);
        assertEq(alice.balance, beforeA);
        assertEq(bob.balance, beforeB);
        vm.expectEmit(true, false, false, true, address(treasury));
        emit PaymentClaimed(alice, 0.4 ether);
        vm.prank(alice);
        treasury.claim();
        _funds(0.6 ether, 0.3 ether, 0.3 ether);
        assertEq(treasury.claimable(alice), 0);
        assertEq(alice.balance - beforeA, 0.4 ether);
        vm.prank(bob);
        treasury.claim();
        _funds(0.3 ether, 0, 0.3 ether);
        assertEq(treasury.claimable(bob), 0);
        assertEq(bob.balance - beforeB, 0.3 ether);
        vm.prank(alice);
        vm.expectRevert(Treasury.NothingToClaim.selector);
        treasury.claim();
        vm.expectRevert(abi.encodeWithSelector(DAOGovernance.WrongPhase.selector,
            DAOGovernance.State.Queued, DAOGovernance.State.Executed));
        dao.execute(a);
    }

    function testReservationAccessAndValidation() public {
        vm.prank(alice);
        vm.expectRevert(abi.encodeWithSelector(Treasury.NotGovernance.selector, alice));
        treasury.reservePayment(1, alice, 1);
        // Prank is solely a test of Treasury defense in depth; normal callers use dao.execute.
        vm.prank(address(dao));
        vm.expectRevert(Treasury.InvalidAddress.selector);
        treasury.reservePayment(1, address(0), 1);
        vm.prank(address(dao));
        vm.expectRevert(Treasury.InvalidAddress.selector);
        treasury.reservePayment(1, address(treasury), 1);
        vm.prank(address(dao));
        vm.expectRevert(Treasury.ZeroAmount.selector);
        treasury.reservePayment(1, alice, 0);
        uint256 id = _approved(alice, 0.1 ether);
        dao.execute(id);
        assertTrue(treasury.reservedProposal(id));
        vm.prank(address(dao));
        vm.expectRevert(abi.encodeWithSelector(Treasury.AlreadyReserved.selector, id));
        treasury.reservePayment(id, alice, 1);
        _funds(1 ether, 0.1 ether, 0.9 ether);
    }

    function testInsufficientFundsRollbackAndRetry() public {
        uint256 first = _approved(alice, 0.7 ether);
        uint256 second = _approved(bob, 0.5 ether);
        dao.execute(first);
        _funds(1 ether, 0.7 ether, 0.3 ether);
        vm.expectRevert(abi.encodeWithSelector(Treasury.InsufficientAvailable.selector, 0.3 ether, 0.5 ether));
        dao.execute(second);
        assertEq(uint256(dao.state(second)), uint256(DAOGovernance.State.Queued));
        assertFalse(treasury.reservedProposal(second));
        assertEq(treasury.claimable(bob), 0);
        _funds(1 ether, 0.7 ether, 0.3 ether);
        // Exactly the missing amount makes the second approved proposal executable.
        treasury.deposit{value: 0.2 ether}();
        dao.execute(second);
        assertEq(uint256(dao.state(second)), uint256(DAOGovernance.State.Executed));
        _funds(1.2 ether, 1.2 ether, 0);
        assertEq(treasury.claimable(bob), 0.5 ether);
    }

    function testRejectingRecipientCannotBlockOthers() public {
        RejectingRecipient receiver = new RejectingRecipient();
        uint256 a = _approved(address(receiver), 0.4 ether);
        uint256 b = _approved(bob, 0.3 ether);
        dao.execute(a);
        dao.execute(b);
        vm.expectRevert(Treasury.PaymentFailed.selector);
        receiver.withdraw(treasury);
        assertEq(treasury.claimable(address(receiver)), 0.4 ether);
        _funds(1 ether, 0.7 ether, 0.3 ether);
        vm.prank(bob);
        treasury.claim();
        _funds(0.7 ether, 0.4 ether, 0.3 ether);
        receiver.allowEth();
        receiver.withdraw(treasury);
        assertEq(address(receiver).balance, 0.4 ether);
        assertEq(treasury.claimable(address(receiver)), 0);
        _funds(0.3 ether, 0, 0.3 ether);
    }

    function testEmergencyPausePreservesFundsAndAllowsRetry() public {
        uint256 a = _approved(alice, 0.2 ether);
        uint256 b = _approved(bob, 0.1 ether);
        dao.execute(a);
        dao.pause();
        vm.expectRevert(PAUSED);
        dao.execute(b);
        dao.unpause();
        treasury.pause();
        vm.expectRevert(PAUSED);
        dao.execute(b);
        assertEq(uint256(dao.state(b)), uint256(DAOGovernance.State.Queued));
        vm.prank(alice);
        vm.expectRevert(PAUSED);
        treasury.claim();
        _funds(1 ether, 0.2 ether, 0.8 ether);
        treasury.deposit{value: 0.1 ether}();
        treasury.unpause();
        dao.execute(b);
        vm.prank(alice);
        treasury.claim();
        _funds(0.9 ether, 0.1 ether, 0.8 ether);
    }
}
