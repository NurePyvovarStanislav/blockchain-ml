// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {BitMaps} from "@openzeppelin/contracts/utils/structs/BitMaps.sol";
import {ITreasury} from "./interfaces/ITreasury.sol";

/// @title Treasury
/// @notice Holds ETH and credits approved pull payments, without an administrator withdrawal.
contract Treasury is AccessControl, Pausable, ReentrancyGuard, ITreasury {
    bytes32 public constant PAUSER_ROLE = keccak256("PAUSER_ROLE");
    address public governance;
    uint256 public totalClaimable;
    mapping(address => uint256) public claimable;
    using BitMaps for BitMaps.BitMap;
    // Each word stores flags for 256 proposal IDs, rather than one word per ID.
    BitMaps.BitMap private _reservedProposals;

    /// @notice Whether a proposal has already been reserved (same external getter as before).
    function reservedProposal(uint256 proposalId) public view returns (bool) {
        return _reservedProposals.get(proposalId);
    }

    error InvalidAddress();
    error ZeroAmount();
    error GovernanceAlreadyBound();
    error NotGovernance(address caller);
    error AlreadyReserved(uint256 proposalId);
    error InsufficientAvailable(uint256 available, uint256 requested);
    error NothingToClaim();
    error PaymentFailed();

    event GovernanceBound(address indexed governance);
    event Deposited(address indexed sender, uint256 amount);
    event PaymentReserved(uint256 indexed proposalId, address indexed recipient, uint256 amount);
    event PaymentClaimed(address indexed recipient, uint256 amount);

    /// @notice Set initial administrator and emergency operator.
    constructor(address admin, address pauser) {
        if (admin == address(0) || pauser == address(0)) revert InvalidAddress();
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(PAUSER_ROLE, pauser);
    }

    /// @notice Bind the governance contract once. Verify the address before calling.
    function bindGovernance(address target) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (governance != address(0)) revert GovernanceAlreadyBound();
        if (target == address(0) || target.code.length == 0) revert InvalidAddress();
        governance = target;
        emit GovernanceBound(target);
    }

    /// @notice Deposit nonzero ETH; deposits remain possible during a pause.
    function deposit() external payable { _deposit(); }

    /// @notice Accept ordinary ETH transfers.
    receive() external payable { _deposit(); }

    function _deposit() private {
        if (msg.value == 0) revert ZeroAmount();
        emit Deposited(msg.sender, msg.value);
    }

    /// @inheritdoc ITreasury
    function availableBalance() public view override returns (uint256) {
        return address(this).balance - totalClaimable;
    }

    /// @inheritdoc ITreasury
    function reservePayment(uint256 proposalId, address recipient, uint256 amount)
        external override whenNotPaused
    {
        if (msg.sender != governance) revert NotGovernance(msg.sender);
        if (recipient == address(0) || recipient == address(this)) revert InvalidAddress();
        if (amount == 0) revert ZeroAmount();
        if (_reservedProposals.get(proposalId)) revert AlreadyReserved(proposalId);
        uint256 available = availableBalance();
        if (amount > available) revert InsufficientAvailable(available, amount);
        _reservedProposals.set(proposalId);
        claimable[recipient] += amount;
        totalClaimable += amount;
        emit PaymentReserved(proposalId, recipient, amount);
    }

    /// @notice Withdraw the caller's entire reserved payment, using CEI and reentrancy protection.
    function claim() external nonReentrant whenNotPaused {
        uint256 amount = claimable[msg.sender];
        if (amount == 0) revert NothingToClaim();
        claimable[msg.sender] = 0;
        totalClaimable -= amount;
        // The event and all accounting roll back if the interaction fails.
        emit PaymentClaimed(msg.sender, amount);
        (bool success,) = payable(msg.sender).call{value: amount}("");
        if (!success) revert PaymentFailed();
    }

    /// @notice Stop reservations and withdrawals.
    function pause() external onlyRole(PAUSER_ROLE) { _pause(); }
    /// @notice Resume reservations and withdrawals.
    function unpause() external onlyRole(PAUSER_ROLE) { _unpause(); }
}
