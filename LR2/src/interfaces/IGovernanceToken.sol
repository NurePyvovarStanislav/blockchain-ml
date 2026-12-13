// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

/// @notice Historical token balances consumed by DAO voting.
interface IGovernanceToken {
    /// @notice Return the balance at the end of a past block.
    function balanceAt(address account, uint256 blockNumber) external view returns (uint256);
    /// @notice Return the supply at the end of a past block.
    function totalSupplyAt(uint256 blockNumber) external view returns (uint256);
}
