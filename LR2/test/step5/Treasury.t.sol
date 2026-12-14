// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Test} from "forge-std/Test.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {IAccessControl} from "@openzeppelin/contracts/access/IAccessControl.sol";
import {Treasury} from "../../src/Treasury.sol";

contract TreasuryTest is Test {
    Treasury internal vault;
    address internal constant ALICE = address(0xA11CE);
    address internal constant BOB = address(0xB0B);
    address internal constant PAUSER = address(0xAA55);

    function setUp() public {
        vault = new Treasury(address(this), PAUSER);
        // Only in these unit tests, this test contract plays the role of governance.
        vault.bindGovernance(address(this));
        vm.deal(address(this), 5 ether);
        vault.deposit{value: 1 ether}();
    }

    function testGovernanceBindingIsValidatedAndPermanent() public {
        vm.expectRevert(Treasury.InvalidAddress.selector);
        new Treasury(address(0), PAUSER);
        Treasury fresh = new Treasury(address(this), PAUSER);
        vm.expectRevert(Treasury.InvalidAddress.selector);
        fresh.bindGovernance(address(0));
        vm.expectRevert(Treasury.InvalidAddress.selector);
        fresh.bindGovernance(ALICE);
        vm.expectEmit(address(fresh));
        emit Treasury.GovernanceBound(address(this));
        fresh.bindGovernance(address(this));
        vm.expectRevert(Treasury.GovernanceAlreadyBound.selector);
        fresh.bindGovernance(address(vault));
        assertEq(fresh.governance(), address(this));
    }

    function testDepositsAndPlainTransfersEmitAmounts() public {
        vm.expectRevert(Treasury.ZeroAmount.selector);
        vault.deposit();
        vm.expectEmit(address(vault));
        emit Treasury.Deposited(address(this), 0.5 ether);
        vault.deposit{value: 0.5 ether}();
        vm.expectEmit(address(vault));
        emit Treasury.Deposited(address(this), 0.2 ether);
        (bool ok,) = payable(address(vault)).call{value: 0.2 ether}("");
        assertTrue(ok);
        assertEq(vault.availableBalance(), 1.7 ether);
    }

    function testOnlyGovernanceReservesAndOnlyPauserStops() public {
        bytes32 role = vault.PAUSER_ROLE();
        vm.startPrank(ALICE);
        vm.expectRevert(abi.encodeWithSelector(Treasury.NotGovernance.selector, ALICE));
        vault.reservePayment(1, ALICE, 1);
        vm.expectRevert(abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, ALICE, role));
        vault.pause();
        vm.stopPrank();
        assertFalse(vault.paused());
        assertFalse(vault.reservedProposal(1));
    }

    function testInvalidPaymentDoesNotConsumeId() public {
        vm.expectRevert(Treasury.InvalidAddress.selector);
        vault.reservePayment(7, address(0), 1);
        vm.expectRevert(Treasury.InvalidAddress.selector);
        vault.reservePayment(7, address(vault), 1);
        vm.expectRevert(Treasury.ZeroAmount.selector);
        vault.reservePayment(7, ALICE, 0);
        assertFalse(vault.reservedProposal(7));
        assertEq(vault.totalClaimable(), 0);
    }

    function testCannotUseFundsAlreadyReservedForAnotherAddress() public {
        vault.reservePayment(1, ALICE, 0.6 ether);
        vm.expectRevert(abi.encodeWithSelector(Treasury.InsufficientAvailable.selector, 0.4 ether, 0.4 ether + 1));
        vault.reservePayment(2, BOB, 0.4 ether + 1);
        assertFalse(vault.reservedProposal(2));
        vault.reservePayment(2, BOB, 0.4 ether);
        assertEq(vault.availableBalance(), 0);
        assertEq(vault.totalClaimable(), 1 ether);
    }

    function testBitmapBoundarySurvivesPaymentAndRejectsReuse() public {
        vault.reservePayment(255, ALICE, 2);
        assertFalse(vault.reservedProposal(256));
        vault.reservePayment(256, ALICE, 3);
        assertTrue(vault.reservedProposal(255));
        assertTrue(vault.reservedProposal(256));
        assertFalse(vault.reservedProposal(257));
        vm.prank(ALICE);
        vault.claim();
        vm.expectRevert(abi.encodeWithSelector(Treasury.AlreadyReserved.selector, 256));
        vault.reservePayment(256, BOB, 1);
        assertEq(ALICE.balance, 5);
        assertEq(vault.totalClaimable(), 0);
    }

    function testPauseBlocksReserveAndClaimButAcceptsDeposit() public {
        vault.reservePayment(1, ALICE, 0.1 ether);
        vm.prank(PAUSER);
        vault.pause();
        vault.deposit{value: 0.5 ether}();
        vm.expectRevert(Pausable.EnforcedPause.selector);
        vault.reservePayment(2, BOB, 1);
        vm.expectRevert(Pausable.EnforcedPause.selector);
        vm.prank(ALICE);
        vault.claim();
        assertEq(vault.claimable(ALICE), 0.1 ether);
        vm.prank(PAUSER);
        vault.unpause();
        vm.prank(ALICE);
        vault.claim();
        assertEq(vault.availableBalance(), 1.4 ether);
    }

    function testRejectedTransferRestoresCredit() public {
        // This test contract has no payable receive or fallback.
        vault.reservePayment(1, address(this), 0.4 ether);
        vm.expectRevert(Treasury.PaymentFailed.selector);
        vault.claim();
        assertEq(vault.claimable(address(this)), 0.4 ether);
        assertEq(vault.totalClaimable(), 0.4 ether);
        assertEq(vault.availableBalance(), 0.6 ether);
        assertEq(address(vault).balance, 1 ether);
    }

    function testFuzzClaimLeavesOtherCreditIntact(uint256 a, uint256 b) public {
        a = bound(a, 1, 1 ether - 1);
        b = bound(b, 1, 1 ether - a);
        vault.reservePayment(1, ALICE, a);
        vault.reservePayment(2, BOB, b);
        vm.expectEmit(address(vault));
        emit Treasury.PaymentClaimed(ALICE, a);
        vm.prank(ALICE);
        vault.claim();
        assertEq(ALICE.balance, a);
        assertEq(vault.claimable(ALICE), 0);
        assertEq(vault.claimable(BOB), b);
        assertEq(vault.totalClaimable(), b);
        assertEq(vault.availableBalance(), 1 ether - a - b);
        vm.expectRevert(Treasury.NothingToClaim.selector);
        vm.prank(ALICE);
        vault.claim();
    }
}
