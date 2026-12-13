// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Test} from "forge-std/Test.sol";
import {GovernanceToken} from "../src/GovernanceToken.sol";
import {Treasury} from "../src/Treasury.sol";
import {SybilRegistry} from "../src/SybilRegistry.sol";
import {DAOGovernance} from "../src/DAOGovernance.sol";

/// @notice Initial contract acceptance tests; the complete suite is developed in LR2 Step 5.
contract LR2Step2Test is Test {
    GovernanceToken internal token;
    Treasury internal treasury;
    SybilRegistry internal registry;
    DAOGovernance internal dao;
    address internal alice;
    address internal bob;
    address internal oracle;
    address internal recipient;
    address[] internal sybils;
    bytes32 internal constant VERSION = bytes32("stub-v1");
    // SHA-256 is a precompile call. Compute the hashes once at deployment so
    // a one-shot prank or expectRevert targets the DAO, not the precompile.
    bytes32 internal immutable DATA_HASH = sha256("step2-data");
    bytes32 internal immutable REPORT_HASH = sha256("step2-report");
    bytes32 internal constant GROUP = bytes32("demo30");

    event AnalysisCompleted(uint256 indexed id, uint256 count, uint256 adjustedFor, uint256 adjustedAgainst);
    event OracleReplaced(address indexed previous, address indexed next);

    function setUp() public {
        alice = makeAddr("alice");
        bob = makeAddr("bob");
        oracle = makeAddr("oracle");
        recipient = makeAddr("recipient");
        token = new GovernanceToken(address(this), 1000 ether);
        treasury = new Treasury(address(this), address(this));
        registry = new SybilRegistry(address(this));
        dao = new DAOGovernance(
            token, treasury, registry, address(this), address(this), address(this), oracle, 60, 60, 120, 60
        );
        treasury.bindGovernance(address(dao));
        registry.bindGovernance(address(dao));
        registry.registerModel(VERSION, sha256("stub-model-artifact"));
        registry.setActiveModelVersion(VERSION);
        assertTrue(token.transfer(alice, 400 ether));
        assertTrue(token.transfer(bob, 120 ether));
        for (uint256 i; i < 30; ++i) {
            address voter = address(uint160(0x10000 + i));
            sybils.push(voter);
            assertTrue(token.transfer(voter, 16 ether));
        }
        vm.roll(block.number + 1);
        vm.deal(address(this), 2 ether);
        treasury.deposit{value: 1 ether}();
    }

    function _propose() internal returns (uint256) {
        return dao.propose(recipient, 0.1 ether, "LR2 contract acceptance");
    }

    function _salt(address voter) internal pure returns (bytes32) {
        return keccak256(abi.encode("local-test-only", voter));
    }

    function _commit(uint256 id, address voter, bool support) internal {
        bytes32 commitment = dao.commitmentHash(id, voter, support, _salt(voter));
        vm.prank(voter);
        dao.commitVote(id, commitment);
    }

    function _reveal(uint256 id, address voter, bool support) internal {
        bytes32 salt = _salt(voter);
        vm.prank(voter);
        dao.revealVote(id, support, salt);
    }

    function _twoVoters() internal returns (uint256 id) {
        id = _propose();
        _commit(id, alice, true);
        _commit(id, bob, false);
        DAOGovernance.Proposal memory p = dao.getProposal(id);
        vm.warp(p.commitEnd);
        _reveal(id, alice, true);
        _reveal(id, bob, false);
        vm.warp(p.revealEnd);
    }

    function _marksHash(uint256 id, address[] memory voters, bytes32[] memory groups)
        internal
        view
        returns (bytes32 h)
    {
        h = keccak256(abi.encode(block.chainid, address(dao), id, VERSION, DATA_HASH, REPORT_HASH, voters.length));
        for (uint256 i; i < voters.length; ++i) h = keccak256(abi.encode(h, voters[i], groups[i]));
    }

    function _begin(uint256 id, address[] memory voters, bytes32[] memory groups) internal {
        bytes32 digest = _marksHash(id, voters, groups);
        vm.prank(oracle);
        dao.beginAnalysis(id, VERSION, DATA_HASH, REPORT_HASH, digest, voters.length);
    }

    function _single(address voter) internal pure returns (address[] memory voters, bytes32[] memory groups) {
        voters = new address[](1);
        groups = new bytes32[](1);
        voters[0] = voter;
        groups[0] = GROUP;
    }

    function _wrongPhase(DAOGovernance.State expected, DAOGovernance.State actual) internal {
        vm.expectRevert(abi.encodeWithSelector(DAOGovernance.WrongPhase.selector, expected, actual));
    }

    function testDemo30CorrectsOutcomeAndPays() public {
        uint256 id = _propose();
        assertEq(dao.getProposal(id).quorum, 200 ether);
        _commit(id, alice, true);
        _commit(id, bob, false);
        for (uint256 i; i < sybils.length; ++i) _commit(id, sybils[i], false);
        DAOGovernance.Proposal memory p = dao.getProposal(id);
        vm.warp(p.commitEnd);
        _reveal(id, alice, true);
        _reveal(id, bob, false);
        for (uint256 i; i < sybils.length; ++i) _reveal(id, sybils[i], false);
        vm.warp(p.revealEnd);
        p = dao.getProposal(id);
        assertEq(p.rawFor, 400 ether);
        assertEq(p.rawAgainst, 600 ether);
        assertEq(p.adjustedFor, p.rawFor);
        assertEq(p.adjustedAgainst, 600 ether);
        assertEq(p.revealedCount, 32);
        _wrongPhase(DAOGovernance.State.AwaitingFinalization, DAOGovernance.State.AwaitingAnalysis);
        dao.finalize(id);
        address[] memory voters = sybils;
        bytes32[] memory groups = new bytes32[](30);
        for (uint256 i; i < 30; ++i) groups[i] = GROUP;
        _begin(id, voters, groups);
        vm.prank(oracle);
        dao.submitMarks(id, voters, groups);
        p = dao.getProposal(id);
        assertEq(p.rawFor, 400 ether);
        assertEq(p.rawAgainst, 600 ether);
        assertEq(p.adjustedFor, 400 ether);
        assertEq(p.adjustedAgainst, 240 ether);
        assertEq(p.modelVersion, VERSION);
        assertEq(p.analysis.dataHash, DATA_HASH);
        assertEq(p.analysis.reportHash, REPORT_HASH);
        assertEq(p.analysis.expectedCount, 30);
        assertEq(p.analysis.appliedCount, 30);
        assertEq(p.analysis.marksHash, _marksHash(id, voters, groups));
        assertEq(p.analysis.rollingHash, p.analysis.marksHash);
        for (uint256 i; i < voters.length; ++i) {
            assertEq(registry.getGroup(id, voters[i]), GROUP);
            assertEq(dao.getBallot(id, voters[i]).weight, 16 ether);
        }
        assertEq(registry.getGroup(id, alice), bytes32(0));
        assertEq(registry.getGroup(id, bob), bytes32(0));
        vm.expectEmit(true, false, false, true, address(dao));
        emit AnalysisCompleted(id, 30, 400 ether, 240 ether);
        vm.prank(oracle);
        dao.completeAnalysis(id);
        assertEq(uint256(dao.state(id)), uint256(DAOGovernance.State.AwaitingFinalization));
        dao.finalize(id);
        assertEq(uint256(dao.state(id)), uint256(DAOGovernance.State.Queued));
        p = dao.getProposal(id);
        vm.expectRevert(abi.encodeWithSelector(DAOGovernance.TimelockActive.selector, p.readyAt));
        dao.execute(id);
        vm.warp(p.readyAt);
        dao.execute(id);
        assertTrue(treasury.reservedProposal(id));
        assertEq(treasury.claimable(recipient), 0.1 ether);
        uint256 beforeBalance = recipient.balance;
        vm.prank(recipient);
        treasury.claim();
        assertEq(recipient.balance - beforeBalance, 0.1 ether);
        assertEq(treasury.claimable(recipient), 0);
        assertEq(treasury.totalClaimable(), 0);
        assertEq(address(treasury).balance, 0.9 ether);
        assertEq(uint256(dao.state(id)), uint256(DAOGovernance.State.Executed));
        _wrongPhase(DAOGovernance.State.Queued, DAOGovernance.State.Executed);
        dao.execute(id);

        // DGT has 18 decimals. This fixture uses whole tokens, verified above in base units.
        emit log_named_uint("Revealed votes", p.revealedCount);
        emit log_named_uint("Marked addresses", p.analysis.appliedCount);
        emit log_named_uint("Quorum (DGT)", p.quorum / 1 ether);
        emit log_named_uint("Raw FOR (DGT)", p.rawFor / 1 ether);
        emit log_named_uint("Raw AGAINST (DGT)", p.rawAgainst / 1 ether);
        emit log_named_uint("Adjusted FOR (DGT)", p.adjustedFor / 1 ether);
        emit log_named_uint("Adjusted AGAINST (DGT)", p.adjustedAgainst / 1 ether);
        emit log_named_decimal_uint("Claimed (ETH)", recipient.balance - beforeBalance, 18);
    }

    function testEmptyAnalysisCanFinalizeAfterDeadline() public {
        uint256 id = _twoVoters();
        _begin(id, new address[](0), new bytes32[](0));
        vm.prank(oracle);
        dao.completeAnalysis(id);
        vm.warp(dao.getProposal(id).analysisEnd + 1);
        assertEq(uint256(dao.state(id)), uint256(DAOGovernance.State.AwaitingFinalization));
        dao.finalize(id);
        assertEq(uint256(dao.state(id)), uint256(DAOGovernance.State.Queued));
    }

    function testIncompleteAnalysisExpiresWithoutPayout() public {
        uint256 id = _twoVoters();
        address[] memory voters = new address[](2);
        bytes32[] memory groups = new bytes32[](2);
        voters[0] = bob;
        voters[1] = alice;
        groups[0] = GROUP;
        groups[1] = GROUP;
        _begin(id, voters, groups);
        (address[] memory batch, bytes32[] memory ids) = _single(bob);
        vm.prank(oracle);
        dao.submitMarks(id, batch, ids);
        vm.expectRevert(DAOGovernance.IncompleteAnalysis.selector);
        vm.prank(oracle);
        dao.completeAnalysis(id);
        vm.warp(dao.getProposal(id).analysisEnd);
        assertEq(uint256(dao.state(id)), uint256(DAOGovernance.State.Expired));
        _wrongPhase(DAOGovernance.State.AwaitingFinalization, DAOGovernance.State.Expired);
        dao.finalize(id);
        _wrongPhase(DAOGovernance.State.AwaitingAnalysis, DAOGovernance.State.Expired);
        vm.prank(oracle);
        dao.completeAnalysis(id);
        _wrongPhase(DAOGovernance.State.Queued, DAOGovernance.State.Expired);
        dao.execute(id);
        assertFalse(treasury.reservedProposal(id));
        assertEq(treasury.claimable(recipient), 0);
    }

    function testDuplicateBatchRevertsAtomically() public {
        uint256 id = _twoVoters();
        address[] memory voters = new address[](2);
        bytes32[] memory groups = new bytes32[](2);
        voters[0] = bob;
        voters[1] = bob;
        groups[0] = GROUP;
        groups[1] = bytes32("other");
        _begin(id, voters, groups);
        vm.expectRevert(abi.encodeWithSelector(SybilRegistry.DuplicateFlag.selector, id, bob));
        vm.prank(oracle);
        dao.submitMarks(id, voters, groups);
        DAOGovernance.Proposal memory p = dao.getProposal(id);
        assertEq(p.adjustedAgainst, 120 ether);
        assertEq(p.analysis.appliedCount, 0);
        assertEq(registry.getGroup(id, bob), bytes32(0));
    }

    function testUnrevealedAddressCannotBeMarked() public {
        uint256 id = _twoVoters();
        (address[] memory voters, bytes32[] memory groups) = _single(sybils[0]);
        _begin(id, voters, groups);
        vm.expectRevert(DAOGovernance.VoteNotRevealed.selector);
        vm.prank(oracle);
        dao.submitMarks(id, voters, groups);
    }

    function testWrongDigestCannotComplete() public {
        uint256 id = _twoVoters();
        vm.prank(oracle);
        dao.beginAnalysis(id, VERSION, DATA_HASH, REPORT_HASH, bytes32(uint256(1)), 0);
        vm.expectRevert(DAOGovernance.MarksHashMismatch.selector);
        vm.prank(oracle);
        dao.completeAnalysis(id);
    }

    function testModelVersionPinnedAtCreation() public {
        uint256 id = _twoVoters();
        bytes32 nextVersion = bytes32("stub-v2");
        registry.registerModel(nextVersion, sha256("other-model"));
        registry.setActiveModelVersion(nextVersion);
        vm.expectRevert(DAOGovernance.VersionMismatch.selector);
        vm.prank(oracle);
        dao.beginAnalysis(id, nextVersion, DATA_HASH, REPORT_HASH, bytes32(uint256(1)), 0);
        _begin(id, new address[](0), new bytes32[](0));
        assertEq(dao.getProposal(id).modelVersion, VERSION);
        assertEq(dao.getProposal(_propose()).modelVersion, nextVersion);
    }

    function testOracleRotationKeepsHeaderAndRevokesOld() public {
        uint256 id = _twoVoters();
        (address[] memory voters, bytes32[] memory groups) = _single(bob);
        _begin(id, voters, groups);
        vm.prank(oracle);
        dao.submitMarks(id, voters, groups);
        DAOGovernance.Analysis memory prior = dao.getProposal(id).analysis;
        address next = makeAddr("new-oracle");
        bytes32 role = dao.ORACLE_ROLE();
        vm.expectRevert(DAOGovernance.ManagedOracleRole.selector);
        dao.grantRole(role, next);
        vm.expectRevert(DAOGovernance.ManagedOracleRole.selector);
        dao.revokeRole(role, oracle);
        vm.expectEmit(true, true, false, false, address(dao));
        emit OracleReplaced(oracle, next);
        dao.replaceOracle(next);
        assertEq(dao.currentOracle(), next);
        assertFalse(dao.hasRole(role, oracle));
        assertTrue(dao.hasRole(role, next));
        assertEq(abi.encode(dao.getProposal(id).analysis), abi.encode(prior));
        vm.expectRevert(DAOGovernance.InvalidOracle.selector);
        vm.prank(oracle);
        dao.completeAnalysis(id);
        vm.prank(next);
        dao.completeAnalysis(id);
        assertTrue(dao.getProposal(id).analysis.completed);
    }

    function testOnlyOracleCanStartAnalysis() public {
        uint256 id = _twoVoters();
        vm.expectRevert(DAOGovernance.InvalidOracle.selector);
        dao.beginAnalysis(id, VERSION, DATA_HASH, REPORT_HASH, bytes32(uint256(1)), 0);
    }

    function testPauseBlocksAnalysisButNotVotes() public {
        uint256 id = _propose();
        dao.pause();
        _commit(id, alice, true);
        DAOGovernance.Proposal memory p = dao.getProposal(id);
        vm.warp(p.commitEnd);
        _reveal(id, alice, true);
        vm.warp(p.revealEnd);
        bytes32 digest = _marksHash(id, new address[](0), new bytes32[](0));
        vm.expectRevert(bytes4(keccak256("EnforcedPause()")));
        vm.prank(oracle);
        dao.beginAnalysis(id, VERSION, DATA_HASH, REPORT_HASH, digest, 0);
        dao.unpause();
        _begin(id, new address[](0), new bytes32[](0));
    }

    function testKnownNonClaimingContractsNotRecipients() public {
        vm.expectRevert(DAOGovernance.InvalidProposalInput.selector);
        dao.propose(address(token), 1, "invalid");
        vm.expectRevert(DAOGovernance.InvalidProposalInput.selector);
        dao.propose(address(registry), 1, "invalid");
    }

    function testRegistryRejectsDirectMarksAndDuplicateModels() public {
        vm.expectRevert(abi.encodeWithSelector(SybilRegistry.NotGovernance.selector, address(this)));
        registry.recordFlag(1, alice, GROUP);
        bytes32 changedHash = sha256("changed");
        vm.expectRevert(SybilRegistry.ModelAlreadyRegistered.selector);
        registry.registerModel(VERSION, changedHash);
    }
}
