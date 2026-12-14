// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Test} from "forge-std/Test.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {GovernanceToken} from "../../src/GovernanceToken.sol";

contract TokenTest is Test {
    GovernanceToken internal token;
    address internal constant ALICE = address(0xA11CE);
    uint256 internal constant SUPPLY = 1000 ether;

    function setUp() public {
        vm.roll(100);
        token = new GovernanceToken(address(this), SUPPLY);
    }

    function testSupplyMustFitCheckpointAndBePositive() public {
        vm.expectRevert(GovernanceToken.InvalidInitialSupply.selector);
        new GovernanceToken(ALICE, 0);
        vm.expectRevert(GovernanceToken.InvalidInitialSupply.selector);
        new GovernanceToken(ALICE, uint256(type(uint208).max) + 1);
        GovernanceToken largest = new GovernanceToken(ALICE, type(uint208).max);
        vm.roll(101);
        assertEq(largest.balanceAt(ALICE, 100), type(uint208).max);
        assertEq(largest.totalSupplyAt(100), type(uint208).max);
    }

    function testCurrentAndFutureBlocksAreNotSnapshots() public {
        vm.expectRevert(abi.encodeWithSelector(GovernanceToken.FutureLookup.selector, 100, 100));
        token.balanceAt(ALICE, 100);
        vm.expectRevert(abi.encodeWithSelector(GovernanceToken.FutureLookup.selector, 101, 100));
        token.totalSupplyAt(101);
        assertEq(token.totalSupplyAt(99), 0);
    }

    function testLastBalanceInBlockWinsAndSelfTransferPreservesIt() public {
        vm.expectEmit(address(token));
        emit IERC20.Transfer(address(this), ALICE, 40 ether);
        assertTrue(token.transfer(ALICE, 40 ether));
        assertTrue(token.transfer(ALICE, 2 ether));
        vm.prank(ALICE);
        assertTrue(token.transfer(ALICE, 1 ether));
        vm.roll(101);
        assertEq(token.balanceAt(ALICE, 100), 42 ether);
        assertEq(token.balanceAt(address(this), 100), 958 ether);
    }

    function testLookupAcrossOldRecentAndEmptyBlocks() public {
        for (uint256 i; i < 10; ++i) {
            vm.roll(102 + 2 * i);
            assertTrue(token.transfer(ALICE, 1 ether));
        }
        vm.roll(121);
        assertEq(token.balanceAt(ALICE, 101), 0);
        assertEq(token.balanceAt(ALICE, 103), 1 ether);
        assertEq(token.balanceAt(ALICE, 119), 9 ether);
        assertEq(token.balanceAt(ALICE, 120), 10 ether);
    }

    function testFuzzTransfersPreservePastBalances(uint256 first, uint256 returned) public {
        first = bound(first, 1, SUPPLY);
        returned = bound(returned, 0, first);
        assertTrue(token.transfer(ALICE, first));
        vm.roll(101);
        vm.prank(ALICE);
        assertTrue(token.transfer(address(this), returned));
        vm.roll(102);
        assertEq(token.balanceAt(ALICE, 100), first);
        assertEq(token.balanceAt(ALICE, 101), first - returned);
        assertEq(token.balanceAt(address(this), 101), SUPPLY - first + returned);
        assertEq(token.totalSupplyAt(101), SUPPLY);
    }
}
