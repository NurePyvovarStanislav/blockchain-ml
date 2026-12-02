// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {SafeCast} from "@openzeppelin/contracts/utils/math/SafeCast.sol";
import {Math} from "@openzeppelin/contracts/utils/math/Math.sol";
import {IGovernanceToken} from "./interfaces/IGovernanceToken.sol";
import {ITreasury} from "./interfaces/ITreasury.sol";

/// @title DAOGovernance
/// @notice Historical balance weighted commit-reveal voting for ETH spending.
contract DAOGovernance is AccessControl, Pausable {
    bytes32 public constant PROPOSER_ROLE = keccak256("PROPOSER_ROLE");
    bytes32 public constant PAUSER_ROLE = keccak256("PAUSER_ROLE");
    uint256 public constant QUORUM_PERCENT = 20;
    uint256 public constant MAX_PAGE_SIZE = 50;
    uint256 public constant MAX_DESCRIPTION_BYTES = 256;
    IGovernanceToken public immutable token;
    ITreasury public immutable treasury;
    uint256 public immutable commitDuration;
    uint256 public immutable revealDuration;
    uint256 public immutable timelock;
    uint256 public proposalCount;

    enum State { Commit, Reveal, AwaitingFinalization, Queued, Rejected, Executed }
    struct Proposal {
        address proposer;
        address recipient;
        uint256 amount;
        uint256 snapshotBlock;
        uint256 commitEnd;
        uint256 revealEnd;
        uint256 readyAt;
        uint256 quorum;
        uint256 forVotes;
        uint256 againstVotes;
        State outcome; // Commit is the sentinel until finalization.
        string description;
    }
    // Compact internal storage. The public Proposal DTO keeps its original ABI.
    // 48 + 64 + 64 + 64 + 8 = 248 bits in a single storage slot.
    struct StoredProposal {
        address proposer;
        address recipient;
        uint256 amount;
        uint48 snapshotBlock;
        uint64 commitEnd;
        uint64 revealEnd;
        uint64 readyAt;
        State outcome;
        uint256 quorum;
        uint256 forVotes;
        uint256 againstVotes;
        string description;
    }
    struct Ballot { bytes32 commitment; bool revealed; }
    mapping(uint256 => StoredProposal) private _proposals;
    mapping(uint256 => mapping(address => Ballot)) private _ballots;

    error InvalidConfiguration();
    error InvalidProposalInput();
    error ProposalNotFound(uint256 id);
    error WrongPhase(State expected, State actual);
    error EmptySnapshot();
    error InvalidCommitment();
    error AlreadyCommitted();
    error NoVotingWeight();
    error MissingCommitment();
    error AlreadyRevealed();
    error CommitmentMismatch();
    error TimelockActive(uint256 readyAt);
    error InvalidPageSize();

    event ProposalCreated(uint256 indexed id, address indexed proposer, address indexed recipient,
        uint256 amount, uint256 snapshotBlock, uint256 commitEnd, uint256 revealEnd, uint256 quorum, string description);
    event VoteCommitted(uint256 indexed id, address indexed voter, bytes32 commitment);
    event VoteRevealed(uint256 indexed id, address indexed voter, bool support, uint256 weight);
    event ProposalFinalized(uint256 indexed id, bool passed, uint256 forVotes, uint256 againstVotes, uint256 readyAt);
    event ProposalExecuted(uint256 indexed id, address indexed recipient, uint256 amount);

    /// @notice Configure trusted contracts, initial roles and positive phase durations in seconds.
    constructor(IGovernanceToken token_, ITreasury treasury_, address admin, address proposer,
        address pauser, uint256 commitSeconds, uint256 revealSeconds, uint256 delaySeconds)
    {
        if (address(token_).code.length == 0 || address(treasury_).code.length == 0 ||
            admin == address(0) || proposer == address(0) || pauser == address(0) ||
            commitSeconds == 0 || revealSeconds == 0 || delaySeconds == 0 ||
            commitSeconds > 365 days || revealSeconds > 365 days || delaySeconds > 365 days)
            revert InvalidConfiguration();
        token = token_;
        treasury = treasury_;
        commitDuration = commitSeconds;
        revealDuration = revealSeconds;
        timelock = delaySeconds;
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(PROPOSER_ROLE, proposer);
        _grantRole(PAUSER_ROLE, pauser);
    }

    /// @notice Create a spending proposal using the previous block's immutable snapshot.
    /// @return id New proposal identifier, starting at one.
    function propose(address recipient, uint256 amount, string calldata description)
        external onlyRole(PROPOSER_ROLE) whenNotPaused returns (uint256 id)
    {
        if (recipient == address(0) || recipient == address(treasury) || recipient == address(this) ||
            amount == 0 || bytes(description).length == 0 || bytes(description).length > MAX_DESCRIPTION_BYTES)
            revert InvalidProposalInput();
        if (block.number == 0) revert EmptySnapshot();
        uint256 snapshot = block.number - 1;
        uint256 supply = token.totalSupplyAt(snapshot);
        if (supply == 0) revert EmptySnapshot();
        id = ++proposalCount;
        StoredProposal storage p = _proposals[id];
        p.proposer = msg.sender;
        p.recipient = recipient;
        p.amount = amount;
        p.snapshotBlock = SafeCast.toUint48(snapshot);
        p.commitEnd = SafeCast.toUint64(block.timestamp + commitDuration);
        p.revealEnd = SafeCast.toUint64(uint256(p.commitEnd) + revealDuration);
        p.quorum = Math.mulDiv(supply, QUORUM_PERCENT, 100, Math.Rounding.Ceil);
        p.description = description;
        _emitCreated(id, p);
    }

    function _emitCreated(uint256 id, StoredProposal storage p) private {
        emit ProposalCreated(id, p.proposer, p.recipient, p.amount, p.snapshotBlock,
            p.commitEnd, p.revealEnd, p.quorum, p.description);
    }

    function _proposal(uint256 id) private view returns (StoredProposal storage p) {
        if (id == 0 || id > proposalCount) revert ProposalNotFound(id);
        return _proposals[id];
    }

    function _state(StoredProposal storage p) private view returns (State) {
        if (p.outcome != State.Commit) return p.outcome;
        if (block.timestamp < p.commitEnd) return State.Commit;
        if (block.timestamp < p.revealEnd) return State.Reveal;
        return State.AwaitingFinalization;
    }

    function _requireState(StoredProposal storage p, State expected) private view {
        State actual = _state(p);
        if (actual != expected) revert WrongPhase(expected, actual);
    }

    /// @notice Effective proposal state, including time-dependent phases.
    function state(uint256 id) external view returns (State) { return _state(_proposal(id)); }

    /// @notice Read the details of one proposal. Use state(id) for the effective phase.
    function getProposal(uint256 id) external view returns (Proposal memory) { return _asProposal(_proposal(id)); }

    /// @dev Expand the packed storage representation without changing the external tuple.
    function _asProposal(StoredProposal storage p) private view returns (Proposal memory result) {
        result.proposer = p.proposer;
        result.recipient = p.recipient;
        result.amount = p.amount;
        result.snapshotBlock = p.snapshotBlock;
        result.commitEnd = p.commitEnd;
        result.revealEnd = p.revealEnd;
        result.readyAt = p.readyAt;
        result.quorum = p.quorum;
        result.forVotes = p.forVotes;
        result.againstVotes = p.againstVotes;
        result.outcome = p.outcome;
        result.description = p.description;
    }

    /// @notice Read at most 50 proposals; offset is zero-based, IDs are one-based.
    function getProposals(uint256 offset, uint256 limit) external view returns (Proposal[] memory page) {
        if (limit == 0 || limit > MAX_PAGE_SIZE) revert InvalidPageSize();
        if (offset >= proposalCount) return new Proposal[](0);
        uint256 length = Math.min(limit, proposalCount - offset);
        page = new Proposal[](length);
        for (uint256 i; i < length; ++i) page[i] = _asProposal(_proposals[offset + i + 1]);
    }

    /// @notice Read a voter's public commitment and reveal flag.
    function getBallot(uint256 id, address voter) external view returns (Ballot memory) {
        _proposal(id);
        return _ballots[id][voter];
    }

    /// @notice Return the voter's fixed historical weight for this proposal.
    function votingWeight(uint256 id, address voter) public view returns (uint256) {
        return token.balanceAt(voter, _proposal(id).snapshotBlock);
    }

    /// @notice Compute the domain-separated commitment. Compute locally for secret votes.
    /// @dev Never send the salt as a transaction before reveal.
    function commitmentHash(uint256 id, address voter, bool support, bytes32 salt) public view returns (bytes32) {
        return keccak256(abi.encode(block.chainid, address(this), id, voter, support, salt));
    }

    /// @notice Submit exactly one nonzero commitment from an eligible historical holder.
    function commitVote(uint256 id, bytes32 commitment) external {
        StoredProposal storage p = _proposal(id);
        _requireState(p, State.Commit);
        if (commitment == bytes32(0)) revert InvalidCommitment();
        Ballot storage ballot = _ballots[id][msg.sender];
        if (ballot.commitment != bytes32(0)) revert AlreadyCommitted();
        if (token.balanceAt(msg.sender, p.snapshotBlock) == 0) revert NoVotingWeight();
        ballot.commitment = commitment;
        emit VoteCommitted(id, msg.sender, commitment);
    }

    /// @notice Reveal an earlier commitment once; tally the snapshot balance.
    function revealVote(uint256 id, bool support, bytes32 salt) external {
        StoredProposal storage p = _proposal(id);
        _requireState(p, State.Reveal);
        Ballot storage ballot = _ballots[id][msg.sender];
        if (ballot.commitment == bytes32(0)) revert MissingCommitment();
        if (ballot.revealed) revert AlreadyRevealed();
        if (ballot.commitment != commitmentHash(id, msg.sender, support, salt)) revert CommitmentMismatch();
        uint256 weight = token.balanceAt(msg.sender, p.snapshotBlock);
        ballot.revealed = true;
        if (support) p.forVotes += weight;
        else p.againstVotes += weight;
        emit VoteRevealed(id, msg.sender, support, weight);
    }

    /// @notice Finalize after reveal deadline. Unrevealed commitments have no weight.
    function finalize(uint256 id) external {
        StoredProposal storage p = _proposal(id);
        _requireState(p, State.AwaitingFinalization);
        bool passed = p.forVotes + p.againstVotes >= p.quorum && p.forVotes > p.againstVotes;
        p.outcome = passed ? State.Queued : State.Rejected;
        if (passed) p.readyAt = SafeCast.toUint64(block.timestamp + timelock);
        emit ProposalFinalized(id, passed, p.forVotes, p.againstVotes, p.readyAt);
    }

    /// @notice Reserve a successful proposal after the delay. No ETH is pushed to its recipient.
    function execute(uint256 id) external whenNotPaused {
        StoredProposal storage p = _proposal(id);
        _requireState(p, State.Queued);
        if (block.timestamp < p.readyAt) revert TimelockActive(p.readyAt);
        p.outcome = State.Executed;
        // On a failed reservation, both the state and event are reverted.
        emit ProposalExecuted(id, p.recipient, p.amount);
        treasury.reservePayment(id, p.recipient, p.amount);
    }

    /// @notice Pause creation and execution, not voting or finalization.
    function pause() external onlyRole(PAUSER_ROLE) { _pause(); }
    /// @notice Resume creation and execution.
    function unpause() external onlyRole(PAUSER_ROLE) { _unpause(); }
}
