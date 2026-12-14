// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {IAccessControl} from "@openzeppelin/contracts/access/IAccessControl.sol";
import {DAOGovernance as DAO} from "../../src/DAOGovernance.sol";
import {SybilRegistry} from "../../src/SybilRegistry.sol";
import {DAOFixture} from "./DAOFixture.sol";

contract VotingTest is DAOFixture {
    function testInvalidOracleAndDelayAreRejectedAtDeployment() public {
        vm.expectRevert(DAO.InvalidConfiguration.selector);
        _deploy(registry, address(0), 60);
        vm.expectRevert(DAO.InvalidConfiguration.selector);
        _deploy(registry, ORACLE, 0);
        vm.expectRevert(DAO.InvalidConfiguration.selector);
        _deploy(registry, ORACLE, 365 days + 1);
        DAO longest = _deploy(registry, ORACLE, 365 days);
        assertEq(longest.timelock(), 365 days);
    }

    function testCreationRequiresPastSupplyAndActiveModel() public {
        DAO unconfigured = _deploy(new SybilRegistry(address(this)), ORACLE, 60);
        vm.expectRevert(DAO.UnknownModel.selector);
        vm.prank(PROPOSER);
        unconfigured.propose(RECIPIENT, AMOUNT, "grant");
        vm.roll(100); // The previous block precedes the initial mint.
        vm.expectRevert(DAO.EmptySnapshot.selector);
        _propose();
        vm.roll(0);
        vm.expectRevert(DAO.EmptySnapshot.selector);
        _propose();
        assertEq(dao.proposalCount(), 0);
    }

    function testProposerRoleCanBeGrantedAndRevoked() public {
        bytes32 role = dao.PROPOSER_ROLE();
        bytes memory denied =
            abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, ALICE, role);
        vm.expectRevert(denied);
        vm.prank(ALICE);
        dao.propose(RECIPIENT, AMOUNT, "grant");
        dao.grantRole(role, ALICE);
        vm.prank(ALICE);
        uint256 id = dao.propose(RECIPIENT, AMOUNT, "grant");
        assertEq(dao.getProposal(id).proposer, ALICE);
        dao.revokeRole(role, ALICE);
        vm.expectRevert(denied);
        vm.prank(ALICE);
        dao.propose(RECIPIENT, AMOUNT, "grant");
        assertEq(dao.proposalCount(), 1);
    }

    function testProposalInputBoundariesAndDescriptionInBytes() public {
        vm.startPrank(PROPOSER);
        vm.expectRevert(DAO.InvalidProposalInput.selector);
        dao.propose(address(0), AMOUNT, "grant");
        vm.expectRevert(DAO.InvalidProposalInput.selector);
        dao.propose(address(vault), AMOUNT, "grant");
        vm.expectRevert(DAO.InvalidProposalInput.selector);
        dao.propose(address(dao), AMOUNT, "grant");
        vm.expectRevert(DAO.InvalidProposalInput.selector);
        dao.propose(RECIPIENT, 0, "grant");
        vm.expectRevert(DAO.InvalidProposalInput.selector);
        dao.propose(RECIPIENT, AMOUNT, "");
        string memory atLimit = string(new bytes(256));
        vm.expectRevert(DAO.InvalidProposalInput.selector);
        dao.propose(RECIPIENT, AMOUNT, string.concat(atLimit, "x"));
        uint256 id = dao.propose(RECIPIENT, AMOUNT, atLimit);
        vm.stopPrank();
        assertEq(id, 1);
        assertEq(bytes(dao.getProposal(id).description).length, 256);
    }

    function testCreationEventMatchesStoredSnapshotDeadlinesAndQuorum() public {
        vm.expectEmit(address(dao));
        emit DAO.ProposalCreated(
            1, PROPOSER, RECIPIENT, AMOUNT, 100, START + 60, START + 120, START + 240, 200 ether, VERSION, "grant"
        );
        uint256 id = _propose();
        DAO.Proposal memory p = dao.getProposal(id);
        assertEq(p.snapshotBlock, 100);
        assertEq(p.commitEnd, START + 60);
        assertEq(p.revealEnd, START + 120);
        assertEq(p.analysisEnd, START + 240);
        assertEq(p.quorum, 200 ether);
        assertEq(p.modelVersion, VERSION);
    }

    function testPagesUseZeroBasedOffsetAndRejectUnknownIds() public {
        _propose();
        vm.prank(PROPOSER);
        dao.propose(BOB, 2, "second");
        DAO.Proposal[] memory page = dao.getProposals(1, 50);
        assertEq(page.length, 1);
        assertEq(abi.encode(page[0]), abi.encode(dao.getProposal(2)));
        assertEq(dao.getProposals(2, 1).length, 0);
        vm.expectRevert(DAO.InvalidPageSize.selector);
        dao.getProposals(0, 0);
        vm.expectRevert(DAO.InvalidPageSize.selector);
        dao.getProposals(0, 51);
        vm.expectRevert(abi.encodeWithSelector(DAO.ProposalNotFound.selector, 0));
        dao.state(0);
        vm.expectRevert(abi.encodeWithSelector(DAO.ProposalNotFound.selector, 3));
        dao.getBallot(3, ALICE);
    }

    function testEmptyCommitmentAndReplacementAreRejected() public {
        uint256 id = _propose();
        vm.startPrank(ALICE);
        vm.expectRevert(DAO.InvalidCommitment.selector);
        dao.commitVote(id, 0);
        dao.commitVote(id, "first");
        vm.expectRevert(DAO.AlreadyCommitted.selector);
        dao.commitVote(id, "second");
        vm.stopPrank();
        assertEq(dao.getBallot(id, ALICE).commitment, bytes32("first"));
    }

    function testTransferAfterSnapshotCannotMoveVotingWeight() public {
        uint256 id = _propose();
        vm.prank(ALICE);
        assertTrue(token.transfer(RECIPIENT, 400 ether));
        vm.roll(102);
        assertEq(dao.votingWeight(id, ALICE), 400 ether);
        assertEq(dao.votingWeight(id, RECIPIENT), 0);
        vm.expectRevert(DAO.NoVotingWeight.selector);
        vm.prank(RECIPIENT);
        dao.commitVote(id, "new-owner");
        _commit(id, ALICE, true, "A");
        vm.warp(dao.getProposal(id).commitEnd);
        _reveal(id, ALICE, true, "A");
        assertEq(dao.getBallot(id, ALICE).weight, 400 ether);
        uint256 later = _propose();
        assertEq(dao.votingWeight(later, RECIPIENT), 400 ether);
        assertEq(dao.votingWeight(later, ALICE), 0);
    }

    function testBadRevealDoesNotConsumeTheValidReveal() public {
        uint256 id = _propose();
        _commit(id, ALICE, true, "A");
        vm.warp(dao.getProposal(id).commitEnd);
        vm.expectRevert(DAO.MissingCommitment.selector);
        _reveal(id, BOB, false, "B");
        vm.expectRevert(DAO.CommitmentMismatch.selector);
        _reveal(id, ALICE, false, "A");
        vm.expectRevert(DAO.CommitmentMismatch.selector);
        _reveal(id, ALICE, true, "bad-salt");
        assertEq(dao.getProposal(id).revealedCount, 0);
        _reveal(id, ALICE, true, "A");
        vm.expectRevert(DAO.AlreadyRevealed.selector);
        _reveal(id, ALICE, true, "A");
        assertEq(dao.getProposal(id).rawFor, 400 ether);
        assertEq(dao.getProposal(id).revealedCount, 1);
    }

    function testCommitAndRevealUseHalfOpenTimeWindows() public {
        uint256 id = _propose();
        DAO.Proposal memory p = dao.getProposal(id);
        _commit(id, BOB, false, "B");
        vm.warp(p.commitEnd - 1);
        bytes32 hash = dao.commitmentHash(id, ALICE, true, "A");
        vm.expectEmit(address(dao));
        emit DAO.VoteCommitted(id, ALICE, hash);
        vm.prank(ALICE);
        dao.commitVote(id, hash);
        _wrong(DAO.State.Reveal, DAO.State.Commit);
        _reveal(id, ALICE, true, "A");
        vm.warp(p.commitEnd);
        _wrong(DAO.State.Commit, DAO.State.Reveal);
        dao.commitVote(id, "late");
        vm.expectEmit(address(dao));
        emit DAO.VoteRevealed(id, ALICE, true, 400 ether);
        _reveal(id, ALICE, true, "A");
        vm.warp(p.revealEnd - 1);
        _reveal(id, BOB, false, "B");
        vm.warp(p.revealEnd);
        _wrong(DAO.State.Reveal, DAO.State.AwaitingAnalysis);
        _reveal(id, BOB, false, "B");
        assertEq(dao.getProposal(id).revealedCount, 2);
    }

    function testCannotExecuteDuringCommit() public {
        uint256 id = _propose();
        _wrong(DAO.State.Queued, DAO.State.Commit);
        dao.execute(id);
        assertEq(uint256(dao.state(id)), uint256(DAO.State.Commit));
        assertFalse(vault.reservedProposal(id));
        assertEq(vault.totalClaimable(), 0);
    }

    function testFuzzCommitmentBindsDomainVoterAndChoice(bytes32 salt, bool yes) public {
        uint256 id = _propose();
        bytes32 digest = dao.commitmentHash(id, ALICE, yes, salt);
        assertEq(digest, keccak256(abi.encode(block.chainid, address(dao), id, ALICE, yes, salt)));
        assertNotEq(digest, dao.commitmentHash(id, BOB, yes, salt));
        assertNotEq(digest, dao.commitmentHash(id, ALICE, !yes, salt));
        assertNotEq(digest, dao.commitmentHash(id + 1, ALICE, yes, salt));
        vm.prank(ALICE);
        dao.commitVote(id, digest);
        vm.warp(dao.getProposal(id).commitEnd);
        _reveal(id, ALICE, yes, salt);
        assertEq(dao.getBallot(id, ALICE).support, yes);
    }
}
