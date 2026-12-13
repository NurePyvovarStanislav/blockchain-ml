// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

/// @notice Model and proposal-scoped group registry interface.
interface ISybilRegistry {
    /// @notice Model version selected for new proposals.
    function activeModelVersion() external view returns (bytes32);
    /// @notice SHA-256 of the immutable model artifact, or zero if unknown.
    function modelHash(bytes32 version) external view returns (bytes32);
    /// @notice Bound governance contract.
    function governance() external view returns (address);
    /// @notice Record a unique nonzero mark; restricted to governance.
    function recordFlag(uint256 id, address voter, bytes32 groupId) external;
    /// @notice Read a group ID, or zero if not marked.
    function getGroup(uint256 id, address voter) external view returns (bytes32);
}
