// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Test} from "forge-std/Test.sol";
import {Treasury} from "../src/Treasury.sol";

/// @dev Stateful test driver. Only the three actions below are fuzzed.
contract TreasuryHandler is Test {
    Treasury public immutable treasury;
    address[3] public recipients = [address(0xA11CE), address(0xB0B), address(0xCAFE)];
    uint256 private nextId = 1;

    constructor(Treasury target) { treasury = target; }

    function deposit(uint256 raw) external {
        uint256 amount = _bound(raw, 1, 1 ether);
        vm.deal(address(this), amount);
        treasury.deposit{value: amount}();
    }

    function reserve(uint256 raw, uint256 index) external {
        uint256 available = treasury.availableBalance();
        if (available == 0) return;
        uint256 amount = _bound(raw, 1, available);
        treasury.reservePayment(nextId++, recipients[index % 3], amount);
    }

    function claim(uint256 index) external {
        address recipient = recipients[index % 3];
        if (treasury.claimable(recipient) == 0) return;
        vm.prank(recipient);
        treasury.claim();
    }
}

/// @notice Stateful invariant for arbitrary sequences of legitimate Treasury operations.
contract Step5InvariantTest is Test {
    Treasury private treasury;
    TreasuryHandler private handler;

    function setUp() public {
        treasury = new Treasury(address(this), address(this));
        handler = new TreasuryHandler(treasury);
        treasury.bindGovernance(address(handler));
        vm.deal(address(this), 1 ether);
        treasury.deposit{value: 1 ether}();

        bytes4[] memory selectors = new bytes4[](3);
        selectors[0] = TreasuryHandler.deposit.selector;
        selectors[1] = TreasuryHandler.reserve.selector;
        selectors[2] = TreasuryHandler.claim.selector;
        targetContract(address(handler));
        targetSelector(FuzzSelector({addr: address(handler), selectors: selectors}));
    }

    function invariant_TreasurySolvencyAndAccounting() public view {
        uint256 reserved = treasury.totalClaimable();
        uint256 balance = address(treasury).balance;
        uint256 sum;
        for (uint256 i; i < 3; ++i) sum += treasury.claimable(handler.recipients(i));
        assertEq(sum, reserved, "Reserved liabilities mismatch");
        assertLe(reserved, balance, "Insolvent treasury");
        assertEq(treasury.availableBalance() + reserved, balance, "Free-balance mismatch");
    }
}
