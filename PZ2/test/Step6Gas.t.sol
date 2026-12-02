// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Test} from "forge-std/Test.sol";
import {GovernanceToken} from "../src/GovernanceToken.sol";
import {DAOGovernance} from "../src/DAOGovernance.sol";
import {Treasury} from "../src/Treasury.sol";

/// @notice Identical successful lifecycle used for all gas measurements.
/// @dev Measurements include call/ABI overhead and reflect this test's access pattern.
contract Step6GasTest is Test {
    GovernanceToken private token;
    Treasury private treasury;
    DAOGovernance private dao;
    address private constant ALICE = address(0xA11CE);
    address private constant BOB = address(0xB0B);
    bytes32 private constant SALT = keccak256("step6-local-benchmark");

    function setUp() public {
        vm.roll(100);
        vm.warp(1000);
        token = new GovernanceToken(address(this), 1000 ether);
        treasury = new Treasury(address(this), address(this));
        dao = new DAOGovernance(token, treasury, address(this), address(this), address(this), 60, 60, 60);
        treasury.bindGovernance(address(dao));
        token.transfer(ALICE, 600 ether);
        token.transfer(BOB, 400 ether);
        vm.deal(address(this), 2 ether);
        treasury.deposit{value: 1 ether}();
        vm.roll(101);
    }

    function testGasLifecycle() public {
        vm.prank(ALICE);
        uint256 g = gasleft();
        token.transfer(BOB, 1 ether);
        emit log_named_uint("transfer#1", g - gasleft());
        vm.prank(BOB);
        g = gasleft();
        token.transfer(ALICE, 1 ether);
        emit log_named_uint("transfer#2", g - gasleft());
        g = gasleft();
        treasury.deposit{value: 0.1 ether}();
        emit log_named_uint("deposit#1", g - gasleft());
        g = gasleft();
        uint256 a = dao.propose(ALICE, 0.1 ether, "Fund project");
        emit log_named_uint("propose#1", g - gasleft());
        g = gasleft();
        uint256 b = dao.propose(BOB, 0.1 ether, "Fund project");
        emit log_named_uint("propose#2", g - gasleft());

        _commit(a, ALICE, true, "commitVote#1");
        _commit(a, BOB, false, "commitVote#2");
        _commit(b, ALICE, true, "commitVote#3");
        _commit(b, BOB, false, "commitVote#4");
        DAOGovernance.Proposal memory p = dao.getProposal(a);
        assertEq(p.proposer, address(this));
        assertEq(p.recipient, ALICE);
        assertEq(p.amount, 0.1 ether);
        assertEq(p.snapshotBlock, 100);
        assertEq(p.commitEnd, 1060);
        assertEq(p.revealEnd, 1120);
        assertEq(p.quorum, 200 ether);
        assertEq(p.description, "Fund project");

        vm.warp(p.commitEnd);
        _reveal(a, ALICE, true, "revealVote#1");
        _reveal(a, BOB, false, "revealVote#2");
        _reveal(b, ALICE, true, "revealVote#3");
        _reveal(b, BOB, false, "revealVote#4");
        vm.warp(p.revealEnd);
        g = gasleft();
        dao.finalize(a);
        emit log_named_uint("finalize#1", g - gasleft());
        g = gasleft();
        dao.finalize(b);
        emit log_named_uint("finalize#2", g - gasleft());

        p = dao.getProposal(a);
        assertEq(p.forVotes, 600 ether);
        assertEq(p.againstVotes, 400 ether);
        assertEq(p.readyAt, 1180);
        assertEq(uint256(p.outcome), uint256(DAOGovernance.State.Queued));
        vm.warp(p.readyAt);
        g = gasleft();
        dao.execute(a);
        emit log_named_uint("execute#1", g - gasleft());
        g = gasleft();
        dao.execute(b);
        emit log_named_uint("execute#2", g - gasleft());
        assertTrue(treasury.reservedProposal(a));
        assertTrue(treasury.reservedProposal(b));
        assertEq(treasury.totalClaimable(), 0.2 ether);

        vm.prank(ALICE);
        g = gasleft();
        treasury.claim();
        emit log_named_uint("claim#1", g - gasleft());
        vm.prank(BOB);
        g = gasleft();
        treasury.claim();
        emit log_named_uint("claim#2", g - gasleft());
        assertEq(treasury.totalClaimable(), 0);
        assertEq(address(treasury).balance, 0.9 ether);
        assertEq(uint256(dao.state(a)), uint256(DAOGovernance.State.Executed));
        assertEq(uint256(dao.state(b)), uint256(DAOGovernance.State.Executed));
    }

    function _commit(uint256 id, address voter, bool support, string memory label) private {
        bytes32 hash = dao.commitmentHash(id, voter, support, SALT);
        vm.prank(voter);
        uint256 g = gasleft();
        dao.commitVote(id, hash);
        emit log_named_uint(label, g - gasleft());
    }

    function _reveal(uint256 id, address voter, bool support, string memory label) private {
        vm.prank(voter);
        uint256 g = gasleft();
        dao.revealVote(id, support, SALT);
        emit log_named_uint(label, g - gasleft());
    }
}

/// @notice Reservation flags must remain independent at 256-ID boundaries.
contract Step6RegressionTest is Test {
    function testReservationBitmapBoundaries() public {
        Treasury treasury = new Treasury(address(this), address(this));
        // The test contract itself is the authorized governance fixture.
        treasury.bindGovernance(address(this));
        vm.deal(address(this), 1 ether);
        treasury.deposit{value: 1 ether}();
        address recipient = address(0xA11CE);
        uint256[4] memory ids = [uint256(255), 256, 257, type(uint256).max];
        for (uint256 i; i < ids.length; ++i) {
            assertFalse(treasury.reservedProposal(ids[i]));
            treasury.reservePayment(ids[i], recipient, 0.1 ether);
            assertTrue(treasury.reservedProposal(ids[i]));
        }
        assertFalse(treasury.reservedProposal(254));
        assertFalse(treasury.reservedProposal(258));
        for (uint256 i; i < ids.length; ++i) {
            vm.expectRevert(abi.encodeWithSelector(Treasury.AlreadyReserved.selector, ids[i]));
            treasury.reservePayment(ids[i], recipient, 0.1 ether);
        }
        assertEq(treasury.claimable(recipient), 0.4 ether);
        assertEq(treasury.totalClaimable(), 0.4 ether);
        assertEq(treasury.availableBalance(), 0.6 ether);
    }
}
