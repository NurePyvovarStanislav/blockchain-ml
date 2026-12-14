// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {TestBase} from "forge-std/Base.sol";
import {Test} from "forge-std/Test.sol";
import {DAOGovernance as DAO} from "../../src/DAOGovernance.sol";
import {GovernanceToken} from "../../src/GovernanceToken.sol";
import {Treasury} from "../../src/Treasury.sol";
import {SybilRegistry} from "../../src/SybilRegistry.sol";

/// @dev Shared actors and protocol calls for scripted tests and stateful sequences.
abstract contract DAOCalls is TestBase {
    GovernanceToken internal token;
    Treasury internal vault;
    SybilRegistry internal registry;
    DAO internal dao;
    address internal constant ALICE = address(0xA11CE);
    address internal constant BOB = address(0xB0B);
    address internal constant RECIPIENT = address(0xC0FFEE);
    address internal constant PROPOSER = address(0x1010);
    address internal constant PAUSER = address(0x2020);
    address internal constant ORACLE = address(0x3030);
    uint256 internal constant START = 1_000_000;
    uint256 internal constant AMOUNT = 0.1 ether;
    bytes32 internal constant VERSION = "stub-v1";
    bytes32 internal constant GROUP = "group-A";
    bytes32 internal immutable DATA = sha256("snapshot");
    bytes32 internal immutable REPORT = sha256("report");

    function _propose() internal returns (uint256) {
        vm.prank(PROPOSER);
        return dao.propose(RECIPIENT, AMOUNT, "grant");
    }

    function _wrong(DAO.State expected, DAO.State actual) internal {
        vm.expectRevert(abi.encodeWithSelector(DAO.WrongPhase.selector, expected, actual));
    }

    function _commit(uint256 id, address voter, bool yes, bytes32 salt) internal {
        bytes32 digest = dao.commitmentHash(id, voter, yes, salt);
        vm.prank(voter);
        dao.commitVote(id, digest);
    }

    function _reveal(uint256 id, address voter, bool yes, bytes32 salt) internal {
        vm.prank(voter);
        dao.revealVote(id, yes, salt);
    }

    function _vote(uint256 id) internal {
        _commit(id, ALICE, true, "A");
        _commit(id, BOB, false, "B");
        DAO.Proposal memory p = dao.getProposal(id);
        vm.warp(p.commitEnd);
        _reveal(id, ALICE, true, "A");
        _reveal(id, BOB, false, "B");
        vm.warp(p.revealEnd);
    }

    function _voted() internal returns (uint256 id) {
        id = _propose();
        _vote(id);
    }

    function _seed(uint256 id, uint256 count) internal view returns (bytes32) {
        return keccak256(abi.encode(block.chainid, address(dao), id, VERSION, DATA, REPORT, count));
    }

    function _start(uint256 id, bytes32 digest, uint256 count) internal {
        vm.prank(ORACLE);
        dao.beginAnalysis(id, VERSION, DATA, REPORT, digest, count);
    }

    function _mark(uint256 id, address voter, bytes32 group) internal {
        address[] memory who = new address[](1);
        bytes32[] memory groups = new bytes32[](1);
        who[0] = voter;
        groups[0] = group;
        vm.prank(ORACLE);
        dao.submitMarks(id, who, groups);
    }

    function _complete(uint256 id) internal {
        vm.prank(ORACLE);
        dao.completeAnalysis(id);
    }

    function _noMarks(uint256 id) internal {
        _start(id, _seed(id, 0), 0);
        _complete(id);
    }
}

abstract contract DAOFixture is Test, DAOCalls {
    function _deploy(SybilRegistry models, address oracle, uint256 delay) internal returns (DAO) {
        return new DAO(token, vault, models, address(this), PROPOSER, PAUSER, oracle, 60, 60, 120, delay);
    }

    function setUp() public virtual {
        vm.roll(100);
        vm.warp(START);
        token = new GovernanceToken(address(this), 1000 ether);
        vault = new Treasury(address(this), PAUSER);
        registry = new SybilRegistry(address(this));
        dao = _deploy(registry, ORACLE, 60);
        vault.bindGovernance(address(dao));
        registry.bindGovernance(address(dao));
        registry.registerModel(VERSION, sha256("artifact"));
        registry.setActiveModelVersion(VERSION);
        assertTrue(token.transfer(ALICE, 400 ether));
        assertTrue(token.transfer(BOB, 120 ether));
        vm.deal(address(this), 10 ether);
        vault.deposit{value: 1 ether}();
        vm.roll(101);
    }
}
