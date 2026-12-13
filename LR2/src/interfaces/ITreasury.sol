// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

/// @notice Treasury operations available to governance.
interface ITreasury {
    /// @notice Reserve a payment approved by governance.
    function reservePayment(uint256 proposalId, address recipient, uint256 amount) external;
    /// @notice Unreserved ETH in wei.
    function availableBalance() external view returns (uint256);
}
