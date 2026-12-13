// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {ISybilRegistry} from "./interfaces/ISybilRegistry.sol";

/// @title SybilRegistry
/// @notice Immutable model registrations and one group mark per proposal/voter pair.
contract SybilRegistry is AccessControl, ISybilRegistry {
    /// @inheritdoc ISybilRegistry
    address public override governance;
    /// @inheritdoc ISybilRegistry
    bytes32 public override activeModelVersion;
    /// @inheritdoc ISybilRegistry
    mapping(bytes32 => bytes32) public override modelHash;
    mapping(uint256 => mapping(address => bytes32)) private _groups;

    error InvalidAddress();
    error GovernanceAlreadyBound();
    error InvalidModel();
    error ModelAlreadyRegistered();
    error UnknownModel();
    error NotGovernance(address caller);
    error InvalidFlag();
    error DuplicateFlag(uint256 id, address voter);

    event GovernanceBound(address indexed governance);
    event ModelRegistered(bytes32 indexed version, bytes32 artifactHash);
    event ActiveModelChanged(bytes32 indexed version);
    event AddressFlagged(uint256 indexed id, address indexed voter, bytes32 indexed groupId);

    /// @notice Assign the registry administrator.
    constructor(address admin) {
        if (admin == address(0)) revert InvalidAddress();
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
    }

    /// @notice Permanently bind the DAO after deploying it.
    function bindGovernance(address target) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (governance != address(0)) revert GovernanceAlreadyBound();
        if (target == address(0) || target.code.length == 0) revert InvalidAddress();
        governance = target;
        emit GovernanceBound(target);
    }

    /// @notice Register a new version and its SHA-256 artifact hash once.
    function registerModel(bytes32 version, bytes32 artifactHash) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (version == bytes32(0) || artifactHash == bytes32(0)) revert InvalidModel();
        if (modelHash[version] != bytes32(0)) revert ModelAlreadyRegistered();
        modelHash[version] = artifactHash;
        emit ModelRegistered(version, artifactHash);
    }

    /// @notice Select a registered version for subsequent proposals only.
    function setActiveModelVersion(bytes32 version) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (modelHash[version] == bytes32(0)) revert UnknownModel();
        activeModelVersion = version;
        emit ActiveModelChanged(version);
    }

    /// @inheritdoc ISybilRegistry
    function recordFlag(uint256 id, address voter, bytes32 groupId) external override {
        if (msg.sender != governance) revert NotGovernance(msg.sender);
        if (id == 0 || voter == address(0) || groupId == bytes32(0)) revert InvalidFlag();
        if (_groups[id][voter] != bytes32(0)) revert DuplicateFlag(id, voter);
        _groups[id][voter] = groupId;
        emit AddressFlagged(id, voter, groupId);
    }

    /// @inheritdoc ISybilRegistry
    function getGroup(uint256 id, address voter) external view override returns (bytes32) {
        return _groups[id][voter];
    }
}
