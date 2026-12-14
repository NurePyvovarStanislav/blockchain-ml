// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {IAccessControl} from "@openzeppelin/contracts/access/IAccessControl.sol";
import {DAOGovernance as DAO} from "../../src/DAOGovernance.sol";
import {SybilRegistry} from "../../src/SybilRegistry.sol";
import {DAOFixture} from "./DAOFixture.sol";

contract AnalysisTest is DAOFixture {
    function testOnlyAdminCanRecoverFromOracleRenunciation() public {
        uint256 id = _voted();
        bytes32 role = dao.ORACLE_ROLE();
        bytes32 digest = _seed(id, 0);
        vm.expectRevert(DAO.InvalidOracle.selector);
        dao.replaceOracle(address(0));
        vm.expectRevert(DAO.InvalidOracle.selector);
        dao.replaceOracle(ORACLE);
        vm.expectRevert(
            abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, BOB, bytes32(0))
        );
        vm.prank(BOB);
        dao.replaceOracle(BOB);

        vm.prank(ORACLE);
        dao.renounceRole(role, ORACLE);
        vm.expectRevert(abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, ORACLE, role));
        _start(id, digest, 0);
        dao.replaceOracle(ALICE);
        vm.startPrank(ALICE);
        dao.beginAnalysis(id, VERSION, DATA, REPORT, digest, 0);
        dao.completeAnalysis(id);
        vm.stopPrank();
        assertTrue(dao.getProposal(id).analysis.completed);
    }

    function testAnalysisHeaderValidatesHashesAndCountAndIsImmutable() public {
        uint256 id = _voted();
        bytes32 digest = _seed(id, 0);
        vm.startPrank(ORACLE);
        vm.expectRevert(DAO.InvalidAnalysis.selector);
        dao.beginAnalysis(id, VERSION, 0, REPORT, digest, 0);
        vm.expectRevert(DAO.InvalidAnalysis.selector);
        dao.beginAnalysis(id, VERSION, DATA, 0, digest, 0);
        vm.expectRevert(DAO.InvalidAnalysis.selector);
        dao.beginAnalysis(id, VERSION, DATA, REPORT, 0, 0);
        vm.expectRevert(DAO.InvalidAnalysis.selector);
        dao.beginAnalysis(id, VERSION, DATA, REPORT, digest, 3);
        vm.expectEmit(address(dao));
        emit DAO.AnalysisStarted(id, VERSION, DATA, REPORT, digest, 0);
        dao.beginAnalysis(id, VERSION, DATA, REPORT, digest, 0);
        vm.expectRevert(DAO.AnalysisAlreadyStarted.selector);
        dao.beginAnalysis(id, VERSION, DATA, "different", digest, 0);
        vm.stopPrank();
        assertEq(dao.getProposal(id).analysis.reportHash, REPORT);
    }

    function testSubmittingAndClosingRequireHeaderAndOracle() public {
        uint256 id = _voted();
        vm.expectRevert(DAO.AnalysisNotStarted.selector);
        _mark(id, BOB, GROUP);
        vm.expectRevert(DAO.AnalysisNotStarted.selector);
        _complete(id);
        _start(id, keccak256(abi.encode(_seed(id, 1), BOB, GROUP)), 1);
        address[] memory voters = new address[](1);
        bytes32[] memory groups = new bytes32[](1);
        voters[0] = BOB;
        groups[0] = GROUP;
        vm.expectRevert(DAO.InvalidOracle.selector);
        dao.submitMarks(id, voters, groups);
        _mark(id, BOB, GROUP);
        vm.expectRevert(DAO.InvalidOracle.selector);
        dao.completeAnalysis(id);
        _complete(id);
        _wrong(DAO.State.AwaitingAnalysis, DAO.State.AwaitingFinalization);
        _complete(id);
    }

    function testInvalidBatchesLeaveProgressUnchanged() public {
        uint256 id = _voted();
        bytes32 first = _seed(id, 1);
        _start(id, keccak256(abi.encode(first, BOB, GROUP)), 1);
        vm.startPrank(ORACLE);
        vm.expectRevert(DAO.InvalidBatch.selector);
        dao.submitMarks(id, new address[](0), new bytes32[](0));
        vm.expectRevert(DAO.InvalidBatch.selector);
        dao.submitMarks(id, new address[](1), new bytes32[](0));
        vm.expectRevert(DAO.InvalidBatch.selector);
        dao.submitMarks(id, new address[](2), new bytes32[](2));
        vm.stopPrank();
        vm.expectRevert(DAO.InvalidFlag.selector);
        _mark(id, address(0), GROUP);
        vm.expectRevert(DAO.InvalidFlag.selector);
        _mark(id, BOB, 0);
        DAO.Analysis memory a = dao.getProposal(id).analysis;
        assertEq(a.appliedCount, 0);
        assertEq(a.rollingHash, first);
        assertEq(registry.getGroup(id, BOB), bytes32(0));
        _mark(id, BOB, GROUP);
        vm.expectRevert(DAO.InvalidBatch.selector);
        _mark(id, ALICE, GROUP);
        _complete(id);
    }

    function testThirtyOneValidMarksRequireTwoBatches() public {
        // All 31 marks are expected. Only the per-transaction cap blocks the first call.
        address[] memory voters = new address[](31);
        bytes32[] memory groups = new bytes32[](31);
        for (uint256 i; i < 31; ++i) {
            voters[i] = address(uint160(0x10000 + i));
            groups[i] = GROUP;
            assertTrue(token.transfer(voters[i], 1 ether));
        }
        vm.roll(102);
        uint256 id = _propose();
        bytes32 digest = _seed(id, 31);
        for (uint256 i; i < 31; ++i) {
            _commit(id, voters[i], false, bytes32(i));
            digest = keccak256(abi.encode(digest, voters[i], GROUP));
        }
        vm.warp(dao.getProposal(id).commitEnd);
        for (uint256 i; i < 31; ++i) _reveal(id, voters[i], false, bytes32(i));
        vm.warp(dao.getProposal(id).revealEnd);
        _start(id, digest, 31);
        vm.expectRevert(DAO.InvalidBatch.selector);
        vm.prank(ORACLE);
        dao.submitMarks(id, voters, groups);
        assertEq(dao.getProposal(id).analysis.appliedCount, 0);

        address[] memory batch = new address[](30);
        bytes32[] memory labels = new bytes32[](30);
        for (uint256 i; i < 30; ++i) {
            batch[i] = voters[i];
            labels[i] = GROUP;
        }
        vm.prank(ORACLE);
        dao.submitMarks(id, batch, labels);
        assertEq(dao.getProposal(id).analysis.appliedCount, 30);
        _mark(id, voters[30], GROUP);
        _complete(id);
        DAO.Proposal memory p = dao.getProposal(id);
        assertEq(p.analysis.appliedCount, 31);
        assertEq(p.analysis.rollingHash, digest);
        assertEq(p.adjustedAgainst, 7.75 ether);
    }

    function testRightMarkCountInWrongOrderCannotFinalize() public {
        uint256 id = _voted();
        bytes32 first = keccak256(abi.encode(_seed(id, 2), ALICE, GROUP));
        _start(id, keccak256(abi.encode(first, BOB, GROUP)), 2);
        _mark(id, BOB, GROUP);
        _mark(id, ALICE, GROUP);
        DAO.Analysis memory a = dao.getProposal(id).analysis;
        assertEq(a.appliedCount, a.expectedCount);
        assertNotEq(a.rollingHash, a.marksHash);
        vm.expectRevert(DAO.MarksHashMismatch.selector);
        _complete(id);
        _wrong(DAO.State.AwaitingFinalization, DAO.State.AwaitingAnalysis);
        dao.finalize(id);
        assertFalse(vault.reservedProposal(id));
    }

    function testAllMarksButNoCompletionAtDeadlineMeansExpired() public {
        uint256 id = _voted();
        uint256 end = dao.getProposal(id).analysisEnd;
        vm.warp(end - 1);
        _start(id, keccak256(abi.encode(_seed(id, 1), ALICE, GROUP)), 1);
        _mark(id, ALICE, GROUP);
        assertEq(dao.getProposal(id).analysis.appliedCount, 1);
        vm.warp(end);
        _wrong(DAO.State.AwaitingAnalysis, DAO.State.Expired);
        _complete(id);
        assertFalse(dao.getProposal(id).analysis.completed);
        assertEq(uint256(dao.state(id)), uint256(DAO.State.Expired));
        assertFalse(vault.reservedProposal(id));
    }

    function testFuzzAdjustedWeightRoundsDownInBaseUnits(uint256 weight, bool yes) public {
        weight = bound(weight, 1, 480 ether);
        address voter = address(0xD00D);
        assertTrue(token.transfer(voter, weight));
        vm.roll(102);
        uint256 id = _propose();
        _commit(id, voter, yes, "salt");
        vm.warp(dao.getProposal(id).commitEnd);
        _reveal(id, voter, yes, "salt");
        vm.warp(dao.getProposal(id).revealEnd);
        _start(id, keccak256(abi.encode(_seed(id, 1), voter, GROUP)), 1);
        vm.expectEmit(address(registry));
        emit SybilRegistry.AddressFlagged(id, voter, GROUP);
        vm.expectEmit(address(dao));
        emit DAO.VoteAdjusted(id, voter, GROUP, yes, weight, weight / 4);
        _mark(id, voter, GROUP);
        _complete(id);
        DAO.Proposal memory p = dao.getProposal(id);
        assertEq(p.rawFor, yes ? weight : 0);
        assertEq(p.rawAgainst, yes ? 0 : weight);
        uint256 adjusted = yes ? p.adjustedFor : p.adjustedAgainst;
        assertEq(p.adjustedFor + p.adjustedAgainst, adjusted);
        assertLe(4 * adjusted, weight);
        assertLt(weight - 4 * adjusted, 4);
        assertEq(dao.getBallot(id, voter).weight, weight);
    }
}
