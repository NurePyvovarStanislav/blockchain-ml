// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {ERC20} from "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import {Checkpoints} from "@openzeppelin/contracts/utils/structs/Checkpoints.sol";
import {SafeCast} from "@openzeppelin/contracts/utils/math/SafeCast.sol";
import {IGovernanceToken} from "./interfaces/IGovernanceToken.sol";

/// @title GovernanceToken
/// @notice Fixed-supply ERC20 with historical actual balances, not delegated votes.
contract GovernanceToken is ERC20, IGovernanceToken {
    using Checkpoints for Checkpoints.Trace208;
    mapping(address => Checkpoints.Trace208) private _balancesAt;
    Checkpoints.Trace208 private _supplyAt;

    error InvalidInitialSupply();
    error FutureLookup(uint256 requested, uint256 current);

    /// @notice Mint the entire fixed supply to the initial holder. Amount is in base units.
    constructor(address initialHolder, uint256 initialSupply) ERC20("DAO Governance", "DGT") {
        if (initialSupply == 0 || initialSupply > type(uint208).max) revert InvalidInitialSupply();
        _mint(initialHolder, initialSupply);
    }

    /// @notice Historical balance at the end of a strictly past block.
    function balanceAt(address account, uint256 blockNumber) external view override returns (uint256) {
        return _balancesAt[account].upperLookupRecent(_pastBlock(blockNumber));
    }

    /// @notice Historical total supply at the end of a strictly past block.
    function totalSupplyAt(uint256 blockNumber) external view override returns (uint256) {
        return _supplyAt.upperLookupRecent(_pastBlock(blockNumber));
    }

    function _pastBlock(uint256 blockNumber) private view returns (uint48) {
        if (blockNumber >= block.number) revert FutureLookup(blockNumber, block.number);
        return SafeCast.toUint48(blockNumber);
    }

    /// @dev Record end-of-block balances after the standard ERC20 mutation.
    function _update(address from, address to, uint256 value) internal override {
        super._update(from, to, value);
        uint48 key = SafeCast.toUint48(block.number);
        if (from != address(0)) _balancesAt[from].push(key, SafeCast.toUint208(balanceOf(from)));
        if (to != address(0) && to != from) _balancesAt[to].push(key, SafeCast.toUint208(balanceOf(to)));
        if (from == address(0) || to == address(0)) {
            _supplyAt.push(key, SafeCast.toUint208(totalSupply()));
        }
    }
}
