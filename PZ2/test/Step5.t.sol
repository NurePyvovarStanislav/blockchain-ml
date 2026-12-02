// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Test} from "forge-std/Test.sol";
import {GovernanceToken} from "../src/GovernanceToken.sol";
import {DAOGovernance} from "../src/DAOGovernance.sol";
import {Treasury} from "../src/Treasury.sol";
import {IGovernanceToken} from "../src/interfaces/IGovernanceToken.sol";
import {ITreasury} from "../src/interfaces/ITreasury.sol";
import {IAccessControl} from "@openzeppelin/contracts/access/IAccessControl.sol";
import {IERC20Errors} from "@openzeppelin/contracts/interfaces/draft-IERC6093.sol";

/// @notice Additional negative, event, boundary and fuzz tests for the deployed-contract code.
contract Step5Test is Test {
    GovernanceToken private token;
    Treasury private treasury;
    DAOGovernance private dao;
    address private constant ALICE = address(0xA11CE);
    address private constant BOB = address(0xB0B);
    address private constant OUTSIDER = address(0xCAFE);
    bytes32 private constant SALT = keccak256("step5-local-test");
    bytes4 private constant PAUSED = bytes4(keccak256("EnforcedPause()"));
    bytes4 private constant NOT_PAUSED = bytes4(keccak256("ExpectedPause()"));

    event Transfer(address indexed from, address indexed to, uint256 value);
    event Approval(address indexed owner, address indexed spender, uint256 value);
    event RoleGranted(bytes32 indexed role, address indexed account, address indexed sender);
    event RoleRevoked(bytes32 indexed role, address indexed account, address indexed sender);
    event Paused(address account);
    event Unpaused(address account);
    event GovernanceBound(address indexed governance);
    event ProposalCreated(uint256 indexed id, address indexed proposer, address indexed recipient,
        uint256 amount, uint256 snapshotBlock, uint256 commitEnd, uint256 revealEnd, uint256 quorum, string description);
    event VoteCommitted(uint256 indexed id, address indexed voter, bytes32 commitment);
    event VoteRevealed(uint256 indexed id, address indexed voter, bool support, uint256 weight);
    event ProposalFinalized(uint256 indexed id, bool passed, uint256 forVotes, uint256 againstVotes, uint256 readyAt);
    event ProposalExecuted(uint256 indexed id, address indexed recipient, uint256 amount);

    function setUp() public {
        vm.roll(100);
        vm.warp(1000);
        token = new GovernanceToken(address(this), 1000 ether);
        treasury = new Treasury(address(this), address(this));
        dao = new DAOGovernance(token, treasury, address(this), address(this), address(this), 60, 60, 60);
        treasury.bindGovernance(address(dao));
        assertTrue(token.transfer(ALICE, 600 ether));
        assertTrue(token.transfer(BOB, 400 ether));
        vm.deal(address(this), 3 ether);
        treasury.deposit{value: 1 ether}();
        vm.roll(101);
    }

    function _propose() private returns (uint256) {
        return dao.propose(OUTSIDER, 0.1 ether, "Step 5");
    }

    function _commit(DAOGovernance target, uint256 id, address voter, bool support) private {
        bytes32 hash = target.commitmentHash(id, voter, support, SALT);
        vm.prank(voter);
        target.commitVote(id, hash);
    }

    function _reveal(DAOGovernance target, uint256 id, address voter, bool support) private {
        vm.prank(voter);
        target.revealVote(id, support, SALT);
    }

    function _phaseError(DAOGovernance.State wanted, DAOGovernance.State actual) private {
        vm.expectRevert(abi.encodeWithSelector(DAOGovernance.WrongPhase.selector, wanted, actual));
    }

    function _unauthorized(address caller, bytes32 role) private {
        vm.expectRevert(abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, caller, role));
    }

    function _badConfiguration(IGovernanceToken t, ITreasury tr, address admin, address proposer,
        address pauser, uint256 c, uint256 r, uint256 delay) private {
        vm.expectRevert(DAOGovernance.InvalidConfiguration.selector);
        new DAOGovernance(t, tr, admin, proposer, pauser, c, r, delay);
    }

    function testInvalidDAOConfiguration() public {
        address a = address(this);
        _badConfiguration(IGovernanceToken(address(0)), treasury, a, a, a, 60, 60, 60);
        _badConfiguration(token, ITreasury(OUTSIDER), a, a, a, 60, 60, 60);
        _badConfiguration(token, treasury, address(0), a, a, 60, 60, 60);
        _badConfiguration(token, treasury, a, address(0), a, 60, 60, 60);
        _badConfiguration(token, treasury, a, a, address(0), 60, 60, 60);
        _badConfiguration(token, treasury, a, a, a, 0, 60, 60);
        _badConfiguration(token, treasury, a, a, a, 60, 0, 60);
        _badConfiguration(token, treasury, a, a, a, 60, 60, 0);
        _badConfiguration(token, treasury, a, a, a, 365 days + 1, 60, 60);
        _badConfiguration(token, treasury, a, a, a, 60, 365 days + 1, 60);
        _badConfiguration(token, treasury, a, a, a, 60, 60, 365 days + 1);
        DAOGovernance edge = new DAOGovernance(token, treasury, a, a, a, 1, 365 days, 365 days);
        assertEq(edge.commitDuration(), 1);
        assertEq(edge.revealDuration(), 365 days);
        assertEq(edge.timelock(), 365 days);
    }

    function testInvalidTokenAndTreasuryConfiguration() public {
        vm.expectRevert(GovernanceToken.InvalidInitialSupply.selector);
        new GovernanceToken(ALICE, 0);
        vm.expectRevert(GovernanceToken.InvalidInitialSupply.selector);
        new GovernanceToken(ALICE, uint256(type(uint208).max) + 1);
        vm.expectRevert(abi.encodeWithSelector(IERC20Errors.ERC20InvalidReceiver.selector, address(0)));
        new GovernanceToken(address(0), 1);
        GovernanceToken edge = new GovernanceToken(ALICE, type(uint208).max);
        assertEq(edge.totalSupply(), type(uint208).max);
        vm.expectRevert(Treasury.InvalidAddress.selector);
        new Treasury(address(0), address(this));
        vm.expectRevert(Treasury.InvalidAddress.selector);
        new Treasury(address(this), address(0));
    }

    function _badProposal(address recipient, uint256 amount, string memory description) private {
        vm.expectRevert(DAOGovernance.InvalidProposalInput.selector);
        dao.propose(recipient, amount, description);
    }

    function testProposalInputBoundaries() public {
        _badProposal(address(0), 1, "x");
        _badProposal(address(dao), 1, "x");
        _badProposal(address(treasury), 1, "x");
        _badProposal(OUTSIDER, 0, "x");
        _badProposal(OUTSIDER, 1, "");
        _badProposal(OUTSIDER, 1, string(new bytes(257)));
        assertEq(dao.proposalCount(), 0);
        string memory description = string(new bytes(256));
        vm.expectEmit(true, true, true, true, address(dao));
        emit ProposalCreated(1, address(this), OUTSIDER, 1, 100, 1060, 1120, 200 ether, description);
        uint256 id = dao.propose(OUTSIDER, 1, description);
        assertEq(id, 1);
        assertEq(bytes(dao.getProposal(id).description).length, 256);
    }

    function testEmptySnapshotAndGenesis() public {
        // At the mint block, the previous block has zero supply.
        vm.roll(100);
        vm.expectRevert(DAOGovernance.EmptySnapshot.selector);
        dao.propose(OUTSIDER, 1, "Before mint snapshot");
        vm.roll(0);
        vm.expectRevert(DAOGovernance.EmptySnapshot.selector);
        dao.propose(OUTSIDER, 1, "Genesis");
        assertEq(dao.proposalCount(), 0);
    }

    function testReadBoundariesAndUnknownProposal() public {
        assertEq(dao.getProposals(0, 50).length, 0);
        vm.expectRevert(DAOGovernance.InvalidPageSize.selector);
        dao.getProposals(0, 0);
        uint256 id = _propose();
        vm.expectRevert(abi.encodeWithSelector(DAOGovernance.ProposalNotFound.selector, 0));
        dao.state(0);
        vm.expectRevert(abi.encodeWithSelector(DAOGovernance.ProposalNotFound.selector, id + 1));
        dao.getProposal(id + 1);
        vm.expectRevert(abi.encodeWithSelector(DAOGovernance.ProposalNotFound.selector, id + 1));
        dao.getBallot(id + 1, ALICE);
        vm.expectRevert(abi.encodeWithSelector(DAOGovernance.ProposalNotFound.selector, id + 1));
        dao.votingWeight(id + 1, ALICE);
        vm.expectRevert(abi.encodeWithSelector(DAOGovernance.ProposalNotFound.selector, id + 1));
        dao.commitVote(id + 1, SALT);
        vm.expectRevert(abi.encodeWithSelector(DAOGovernance.ProposalNotFound.selector, id + 1));
        dao.revealVote(id + 1, true, SALT);
        vm.expectRevert(abi.encodeWithSelector(DAOGovernance.ProposalNotFound.selector, id + 1));
        dao.finalize(id + 1);
        vm.expectRevert(abi.encodeWithSelector(DAOGovernance.ProposalNotFound.selector, id + 1));
        dao.execute(id + 1);
        assertEq(dao.getBallot(id, ALICE).commitment, bytes32(0));
        assertFalse(dao.getBallot(id, ALICE).revealed);
        assertEq(dao.getProposals(type(uint256).max, 50).length, 0);
    }

    function testCommitRevealBoundariesAndEvents() public {
        uint256 id = _propose();
        DAOGovernance.Proposal memory p = dao.getProposal(id);
        bytes32 hash = dao.commitmentHash(id, ALICE, true, SALT);
        vm.warp(p.commitEnd - 1);
        vm.prank(ALICE);
        vm.expectRevert(DAOGovernance.InvalidCommitment.selector);
        dao.commitVote(id, bytes32(0));
        vm.prank(OUTSIDER);
        vm.expectRevert(DAOGovernance.NoVotingWeight.selector);
        dao.commitVote(id, hash);
        vm.expectEmit(true, true, false, true, address(dao));
        emit VoteCommitted(id, ALICE, hash);
        vm.prank(ALICE);
        dao.commitVote(id, hash);
        assertEq(dao.getBallot(id, ALICE).commitment, hash);
        _commit(dao, id, BOB, false);
        _phaseError(DAOGovernance.State.Reveal, DAOGovernance.State.Commit);
        vm.prank(ALICE);
        dao.revealVote(id, true, SALT);
        vm.warp(p.commitEnd);
        _phaseError(DAOGovernance.State.Commit, DAOGovernance.State.Reveal);
        vm.prank(ALICE);
        dao.commitVote(id, hash);
        vm.prank(OUTSIDER);
        vm.expectRevert(DAOGovernance.MissingCommitment.selector);
        dao.revealVote(id, true, SALT);
        vm.prank(ALICE);
        vm.expectRevert(DAOGovernance.CommitmentMismatch.selector);
        dao.revealVote(id, true, bytes32(uint256(1)));
        vm.expectEmit(true, true, false, true, address(dao));
        emit VoteRevealed(id, ALICE, true, 600 ether);
        _reveal(dao, id, ALICE, true);
        assertTrue(dao.getBallot(id, ALICE).revealed);
        vm.warp(p.commitEnd + 1);
        _phaseError(DAOGovernance.State.Commit, DAOGovernance.State.Reveal);
        vm.prank(BOB);
        dao.commitVote(id, hash);
        vm.warp(p.revealEnd - 1);
        vm.expectEmit(true, true, false, true, address(dao));
        emit VoteRevealed(id, BOB, false, 400 ether);
        _reveal(dao, id, BOB, false);
        _phaseError(DAOGovernance.State.AwaitingFinalization, DAOGovernance.State.Reveal);
        dao.finalize(id);
        vm.warp(p.revealEnd);
        _phaseError(DAOGovernance.State.Reveal, DAOGovernance.State.AwaitingFinalization);
        vm.prank(ALICE);
        dao.revealVote(id, true, SALT);
        vm.warp(p.revealEnd + 1);
        _phaseError(DAOGovernance.State.Reveal, DAOGovernance.State.AwaitingFinalization);
        vm.prank(BOB);
        dao.revealVote(id, false, SALT);
        // At revealEnd + 1, finalization is still accepted.
        dao.finalize(id);
        assertEq(uint256(dao.state(id)), uint256(DAOGovernance.State.Queued));
    }

    function testFinalizationAndExecutionBoundariesAndEvents() public {
        uint256 id = _propose();
        _commit(dao, id, ALICE, true);
        _phaseError(DAOGovernance.State.AwaitingFinalization, DAOGovernance.State.Commit);
        dao.finalize(id);
        _phaseError(DAOGovernance.State.Queued, DAOGovernance.State.Commit);
        dao.execute(id);
        DAOGovernance.Proposal memory p = dao.getProposal(id);
        vm.warp(p.commitEnd);
        _reveal(dao, id, ALICE, true);
        vm.warp(p.revealEnd);
        uint256 ready = p.revealEnd + dao.timelock();
        vm.expectEmit(true, false, false, true, address(dao));
        emit ProposalFinalized(id, true, 600 ether, 0, ready);
        dao.finalize(id);
        assertEq(dao.getProposal(id).readyAt, ready);
        _phaseError(DAOGovernance.State.AwaitingFinalization, DAOGovernance.State.Queued);
        dao.finalize(id);
        vm.warp(ready - 1);
        vm.expectRevert(abi.encodeWithSelector(DAOGovernance.TimelockActive.selector, ready));
        dao.execute(id);
        vm.warp(ready);
        vm.expectEmit(true, true, false, true, address(dao));
        emit ProposalExecuted(id, OUTSIDER, 0.1 ether);
        dao.execute(id);
        assertEq(uint256(dao.state(id)), uint256(DAOGovernance.State.Executed));
        vm.warp(ready + 1);
        _phaseError(DAOGovernance.State.Queued, DAOGovernance.State.Executed);
        dao.execute(id);
    }

    function testQuorumRoundingAndMajority() public {
        GovernanceToken small = new GovernanceToken(address(this), 11);
        assertTrue(small.transfer(ALICE, 3));
        assertTrue(small.transfer(BOB, 2));
        DAOGovernance local = new DAOGovernance(small, treasury, address(this), address(this), address(this), 60, 60, 60);
        vm.roll(102);
        uint256 below = local.propose(OUTSIDER, 1, "Below");
        uint256 exact = local.propose(OUTSIDER, 1, "Exact");
        uint256 against = local.propose(OUTSIDER, 1, "Against");
        assertEq(local.getProposal(exact).quorum, 3); // ceil(11 * 20 / 100)
        _commit(local, below, BOB, true);
        _commit(local, exact, ALICE, true);
        _commit(local, against, ALICE, false);
        vm.warp(local.getProposal(exact).commitEnd);
        _reveal(local, below, BOB, true);
        _reveal(local, exact, ALICE, true);
        _reveal(local, against, ALICE, false);
        vm.warp(local.getProposal(exact).revealEnd);
        vm.expectEmit(true, false, false, true, address(local));
        emit ProposalFinalized(below, false, 2, 0, 0);
        local.finalize(below);
        local.finalize(exact);
        local.finalize(against);
        assertEq(uint256(local.state(below)), uint256(DAOGovernance.State.Rejected));
        assertEq(uint256(local.state(exact)), uint256(DAOGovernance.State.Queued));
        assertEq(uint256(local.state(against)), uint256(DAOGovernance.State.Rejected));
        _phaseError(DAOGovernance.State.Queued, DAOGovernance.State.Rejected);
        local.execute(against);

        // Equal historical weights produce a tie, not a majority.
        vm.prank(ALICE);
        token.transfer(BOB, 100 ether);
        vm.roll(103);
        uint256 tie = _propose();
        _commit(dao, tie, ALICE, true);
        _commit(dao, tie, BOB, false);
        vm.warp(dao.getProposal(tie).commitEnd);
        _reveal(dao, tie, ALICE, true);
        _reveal(dao, tie, BOB, false);
        vm.warp(dao.getProposal(tie).revealEnd);
        dao.finalize(tie);
        assertEq(uint256(dao.state(tie)), uint256(DAOGovernance.State.Rejected));
    }

    function testGovernanceRolesAndPausePolicy() public {
        bytes32 role = dao.PROPOSER_ROLE();
        bytes32 admin = dao.DEFAULT_ADMIN_ROLE();
        bytes32 pauser = dao.PAUSER_ROLE();
        vm.prank(OUTSIDER);
        _unauthorized(OUTSIDER, admin);
        dao.grantRole(role, OUTSIDER);
        vm.prank(OUTSIDER);
        _unauthorized(OUTSIDER, admin);
        dao.revokeRole(role, ALICE);
        vm.prank(OUTSIDER);
        vm.expectRevert(IAccessControl.AccessControlBadConfirmation.selector);
        dao.renounceRole(role, ALICE);
        vm.expectEmit(true, true, true, true, address(dao));
        emit RoleGranted(role, ALICE, address(this));
        dao.grantRole(role, ALICE);
        vm.expectEmit(true, true, true, true, address(dao));
        emit RoleRevoked(role, ALICE, address(this));
        dao.revokeRole(role, ALICE);
        assertFalse(dao.hasRole(role, ALICE));
        dao.grantRole(role, ALICE);
        vm.expectEmit(true, true, true, true, address(dao));
        emit RoleRevoked(role, ALICE, ALICE);
        vm.prank(ALICE);
        dao.renounceRole(role, ALICE);
        assertFalse(dao.hasRole(role, ALICE));

        vm.prank(OUTSIDER);
        _unauthorized(OUTSIDER, pauser);
        dao.pause();
        vm.prank(OUTSIDER);
        _unauthorized(OUTSIDER, pauser);
        dao.unpause();
        vm.expectRevert(NOT_PAUSED);
        dao.unpause();
        uint256 id = _propose();
        vm.expectEmit(false, false, false, true, address(dao));
        emit Paused(address(this));
        dao.pause();
        vm.expectRevert(PAUSED);
        dao.pause();
        // Existing voters retain voting and finalization rights during emergency pause.
        _commit(dao, id, ALICE, true);
        vm.warp(dao.getProposal(id).commitEnd);
        _reveal(dao, id, ALICE, true);
        vm.warp(dao.getProposal(id).revealEnd);
        dao.finalize(id);
        assertEq(uint256(dao.state(id)), uint256(DAOGovernance.State.Queued));
        vm.expectEmit(false, false, false, true, address(dao));
        emit Unpaused(address(this));
        dao.unpause();
        assertFalse(dao.paused());
    }

    function testTreasuryBindingAndPauseEvents() public {
        Treasury fresh = new Treasury(address(this), address(this));
        vm.expectEmit(true, false, false, true, address(fresh));
        emit GovernanceBound(address(dao));
        fresh.bindGovernance(address(dao));
        bytes32 role = treasury.PAUSER_ROLE();
        vm.prank(OUTSIDER);
        _unauthorized(OUTSIDER, role);
        treasury.pause();
        vm.prank(OUTSIDER);
        _unauthorized(OUTSIDER, role);
        treasury.unpause();
        vm.expectRevert(NOT_PAUSED);
        treasury.unpause();
        vm.expectEmit(false, false, false, true, address(treasury));
        emit Paused(address(this));
        treasury.pause();
        vm.expectRevert(PAUSED);
        treasury.pause();
        vm.expectEmit(false, false, false, true, address(treasury));
        emit Unpaused(address(this));
        treasury.unpause();
        assertFalse(treasury.paused());
        // A zero-value direct transfer fails for the same reason as a zero deposit.
        (bool ok, bytes memory data) = address(treasury).call("");
        assertFalse(ok);
        assertEq(data, abi.encodeWithSelector(Treasury.ZeroAmount.selector));
    }

    function testERC20EventsAndRefusals() public {
        vm.expectEmit(true, true, false, true, address(token));
        emit Transfer(ALICE, BOB, 1 ether);
        vm.prank(ALICE);
        token.transfer(BOB, 1 ether);
        vm.expectEmit(true, true, false, true, address(token));
        emit Approval(ALICE, BOB, 2 ether);
        vm.prank(ALICE);
        token.approve(BOB, 2 ether);
        vm.expectEmit(true, true, false, true, address(token));
        emit Transfer(ALICE, OUTSIDER, 2 ether);
        vm.prank(BOB);
        token.transferFrom(ALICE, OUTSIDER, 2 ether);
        assertEq(token.allowance(ALICE, BOB), 0);
        vm.prank(BOB);
        vm.expectRevert(abi.encodeWithSelector(IERC20Errors.ERC20InsufficientAllowance.selector, BOB, 0, 1));
        token.transferFrom(ALICE, BOB, 1);
        uint256 balance = token.balanceOf(ALICE);
        vm.prank(ALICE);
        vm.expectRevert(abi.encodeWithSelector(IERC20Errors.ERC20InsufficientBalance.selector, ALICE, balance, balance + 1));
        token.transfer(BOB, balance + 1);
        vm.prank(ALICE);
        vm.expectRevert(abi.encodeWithSelector(IERC20Errors.ERC20InvalidReceiver.selector, address(0)));
        token.transfer(address(0), 1);
        vm.prank(ALICE);
        vm.expectRevert(abi.encodeWithSelector(IERC20Errors.ERC20InvalidSpender.selector, address(0)));
        token.approve(address(0), 1);
        assertEq(token.totalSupply(), 1000 ether);
    }

    function testHistoricalLookupAndSameBlockTransfers() public {
        vm.expectRevert(abi.encodeWithSelector(GovernanceToken.FutureLookup.selector, 101, 101));
        token.balanceAt(ALICE, 101);
        vm.expectRevert(abi.encodeWithSelector(GovernanceToken.FutureLookup.selector, 102, 101));
        token.totalSupplyAt(102);
        assertEq(token.balanceAt(ALICE, 99), 0);
        assertEq(token.totalSupplyAt(99), 0);
        vm.prank(ALICE);
        token.transfer(ALICE, 5 ether); // self-transfer exercises the checkpoint branch
        vm.prank(ALICE);
        token.transfer(BOB, 10 ether);
        vm.prank(ALICE);
        token.transfer(BOB, 20 ether);
        vm.roll(102);
        assertEq(token.balanceAt(ALICE, 100), 600 ether);
        assertEq(token.balanceAt(ALICE, 101), 570 ether);
        assertEq(token.balanceAt(BOB, 101), 430 ether);
        assertEq(token.totalSupplyAt(101), 1000 ether);
    }

    function testFuzz_SnapshotWeightIsFixed(uint256 amount) public {
        amount = bound(amount, 0, 600 ether);
        uint256 id = _propose();
        vm.prank(ALICE);
        token.transfer(BOB, amount);
        assertEq(dao.votingWeight(id, ALICE), 600 ether);
        assertEq(dao.votingWeight(id, BOB), 400 ether);
        vm.roll(102);
        assertEq(token.balanceAt(ALICE, 101), 600 ether - amount);
        assertEq(token.balanceAt(BOB, 101), 400 ether + amount);
    }

    function testFuzz_PullPaymentAccounting(uint256 amount) public {
        amount = bound(amount, 1, 1 ether);
        uint256 id = dao.propose(OUTSIDER, amount, "Fuzz withdrawal");
        _commit(dao, id, ALICE, true);
        vm.warp(dao.getProposal(id).commitEnd);
        _reveal(dao, id, ALICE, true);
        vm.warp(dao.getProposal(id).revealEnd);
        dao.finalize(id);
        vm.warp(dao.getProposal(id).readyAt + 1);
        dao.execute(id);
        assertEq(treasury.totalClaimable(), amount);
        uint256 available = treasury.availableBalance();
        uint256 beforeBalance = OUTSIDER.balance;
        vm.prank(OUTSIDER);
        treasury.claim();
        assertEq(OUTSIDER.balance - beforeBalance, amount);
        assertEq(treasury.totalClaimable(), 0);
        assertEq(treasury.claimable(OUTSIDER), 0);
        assertEq(treasury.availableBalance(), available);
        assertEq(address(treasury).balance, 1 ether - amount);
    }
}
