// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {SafeCast} from "@openzeppelin/contracts/utils/math/SafeCast.sol";
import {Math} from "@openzeppelin/contracts/utils/math/Math.sol";
import {IGovernanceToken} from "./interfaces/IGovernanceToken.sol";
import {ISybilRegistry} from "./interfaces/ISybilRegistry.sol";
import {ITreasury} from "./interfaces/ITreasury.sol";

/// @title DAOGovernance
/// @notice Historical balance weighted commit-reveal voting with bounded Sybil analysis.
contract DAOGovernance is AccessControl, Pausable {
    /// @notice Role authorized to create spending proposals.
    bytes32 public constant PROPOSER_ROLE = keccak256("PROPOSER_ROLE");
    /// @notice Role authorized to pause and resume selected operations.
    bytes32 public constant PAUSER_ROLE = keccak256("PAUSER_ROLE");
    /// @notice Role of the single current oracle.
    bytes32 public constant ORACLE_ROLE = keccak256("ORACLE_ROLE");
    /// @notice Maximum number of marks per analysis transaction.
    uint256 public constant MAX_MARKS_BATCH = 30;
    /// @notice Quorum as a percentage of historical supply.
    uint256 public constant QUORUM_PERCENT = 20;
    /// @notice Maximum number of proposals returned per page.
    uint256 public constant MAX_PAGE_SIZE = 50;
    /// @notice Maximum UTF-8 description length in bytes.
    uint256 public constant MAX_DESCRIPTION_BYTES = 256;
    /// @notice Trusted historical-balance token.
    IGovernanceToken public immutable token;
    /// @notice Trusted treasury contract.
    ITreasury public immutable treasury;
    /// @notice Commit phase duration in seconds.
    uint256 public immutable commitDuration;
    /// @notice Reveal phase duration in seconds.
    uint256 public immutable revealDuration;
    /// @notice Trusted model and group registry.
    ISybilRegistry public immutable registry;
    /// @notice Current authorized oracle address.
    address public currentOracle;
    /// @notice Analysis phase duration in seconds.
    uint256 public immutable analysisDuration;
    /// @notice Execution delay in seconds.
    uint256 public immutable timelock;
    /// @notice Number of created proposals.
    uint256 public proposalCount;

    enum State { Commit, Reveal, AwaitingAnalysis, AwaitingFinalization, Queued, Rejected, Executed, Expired }
    struct Analysis {
        bytes32 dataHash;
        bytes32 reportHash;
        bytes32 marksHash;
        bytes32 rollingHash;
        uint256 expectedCount;
        uint256 appliedCount;
        bool started;
        bool completed;
    }
    struct Proposal {
        address proposer;
        address recipient;
        uint256 amount;
        uint256 snapshotBlock;
        uint256 commitEnd;
        uint256 revealEnd;
        uint256 analysisEnd;
        uint256 readyAt;
        uint256 quorum;
        uint256 rawFor;
        uint256 rawAgainst;
        uint256 adjustedFor;
        uint256 adjustedAgainst;
        uint256 revealedCount;
        bytes32 modelVersion;
        Analysis analysis;
        State outcome; // Commit is the sentinel until finalization.
        string description;
    }
    // Compact internal storage. The public Proposal DTO follows the expanded LR1 ABI.
    // 48 + 64 + 64 + 64 + 8 = 248 bits in a single storage slot.
    struct StoredProposal {
        address proposer;
        uint64 analysisEnd; // shares one slot with the 160-bit proposer
        address recipient;
        uint256 amount;
        uint48 snapshotBlock;
        uint64 commitEnd;
        uint64 revealEnd;
        uint64 readyAt;
        State outcome;
        uint256 quorum;
        uint256 rawFor;
        uint256 rawAgainst;
        uint256 adjustedFor;
        uint256 adjustedAgainst;
        uint256 revealedCount;
        bytes32 modelVersion;
        Analysis analysis;
        string description;
    }
    struct Ballot { bytes32 commitment; bool revealed; bool support; uint256 weight; }
    // DGT supply and checkpoints fit uint208. Keep the public Ballot and its uint256 ABI.
    struct StoredBallot { bytes32 commitment; bool revealed; bool support; uint208 weight; }
    mapping(uint256 => StoredProposal) private _proposals;
    mapping(uint256 => mapping(address => StoredBallot)) private _ballots;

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
    error UnknownModel();
    error InvalidOracle();
    error ManagedOracleRole();
    error InvalidAnalysis();
    error VersionMismatch();
    error AnalysisAlreadyStarted();
    error AnalysisNotStarted();
    error InvalidBatch();
    error InvalidFlag();
    error VoteNotRevealed();
    error IncompleteAnalysis();
    error MarksHashMismatch();


    event ProposalCreated(uint256 indexed id, address indexed proposer, address indexed recipient,
        uint256 amount, uint256 snapshotBlock, uint256 commitEnd, uint256 revealEnd, uint256 analysisEnd, uint256 quorum, bytes32 modelVersion, string description);
    event VoteCommitted(uint256 indexed id, address indexed voter, bytes32 commitment);
    event VoteRevealed(uint256 indexed id, address indexed voter, bool support, uint256 weight);
    event ProposalFinalized(uint256 indexed id, bool passed, uint256 forVotes, uint256 againstVotes, uint256 readyAt);
    event AnalysisStarted(uint256 indexed id, bytes32 version, bytes32 dataHash, bytes32 reportHash,
        bytes32 marksHash, uint256 count);
    event VoteAdjusted(uint256 indexed id, address indexed voter, bytes32 indexed groupId,
        bool support, uint256 oldWeight, uint256 newWeight);
    event AnalysisCompleted(uint256 indexed id, uint256 count, uint256 adjustedFor, uint256 adjustedAgainst);
    event OracleReplaced(address indexed previous, address indexed next);
    event ProposalExecuted(uint256 indexed id, address indexed recipient, uint256 amount);

    /// @notice Configure trusted contracts, initial roles and positive phase durations in seconds.
    constructor(IGovernanceToken token_, ITreasury treasury_, ISybilRegistry registry_, address admin, address proposer,
        address pauser, address oracle, uint256 commitSeconds, uint256 revealSeconds, uint256 analysisSeconds, uint256 delaySeconds)
    {
        if (address(token_).code.length == 0 || address(treasury_).code.length == 0 || address(registry_).code.length == 0 ||
            admin == address(0) || proposer == address(0) || pauser == address(0) || oracle == address(0) ||
            commitSeconds == 0 || revealSeconds == 0 || analysisSeconds == 0 || delaySeconds == 0 ||
            commitSeconds > 365 days || revealSeconds > 365 days || analysisSeconds > 365 days || delaySeconds > 365 days)
            revert InvalidConfiguration();
        token = token_;
        treasury = treasury_;
        registry = registry_;
        currentOracle = oracle;
        analysisDuration = analysisSeconds;
        commitDuration = commitSeconds;
        revealDuration = revealSeconds;
        timelock = delaySeconds;
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(PROPOSER_ROLE, proposer);
        _grantRole(PAUSER_ROLE, pauser);
        _grantRole(ORACLE_ROLE, oracle);
    }

    /// @notice Create a spending proposal using the previous block's immutable snapshot.
    /// @return id New proposal identifier, starting at one.
    function propose(address recipient, uint256 amount, string calldata description)
        external onlyRole(PROPOSER_ROLE) whenNotPaused returns (uint256 id)
    {
        if (recipient == address(0) || recipient == address(treasury) || recipient == address(this) ||
            recipient == address(token) || recipient == address(registry) ||
            amount == 0 || bytes(description).length == 0 || bytes(description).length > MAX_DESCRIPTION_BYTES)
            revert InvalidProposalInput();
        if (block.number == 0) revert EmptySnapshot();
        uint256 snapshot = block.number - 1;
        uint256 supply = token.totalSupplyAt(snapshot);
        if (supply == 0) revert EmptySnapshot();
        bytes32 version = registry.activeModelVersion();
        if (version == bytes32(0) || registry.modelHash(version) == bytes32(0)) revert UnknownModel();
        id = ++proposalCount;
        StoredProposal storage p = _proposals[id];
        p.proposer = msg.sender;
        p.recipient = recipient;
        p.amount = amount;
        p.snapshotBlock = SafeCast.toUint48(snapshot);
        p.commitEnd = SafeCast.toUint64(block.timestamp + commitDuration);
        p.revealEnd = SafeCast.toUint64(uint256(p.commitEnd) + revealDuration);
        p.analysisEnd = SafeCast.toUint64(uint256(p.revealEnd) + analysisDuration);
        p.modelVersion = version;
        p.quorum = Math.mulDiv(supply, QUORUM_PERCENT, 100, Math.Rounding.Ceil);
        p.description = description;
        _emitCreated(id, p);
    }

    function _emitCreated(uint256 id, StoredProposal storage p) private {
        emit ProposalCreated(id, p.proposer, p.recipient, p.amount, p.snapshotBlock,
            p.commitEnd, p.revealEnd, p.analysisEnd, p.quorum, p.modelVersion, p.description);
    }

    function _proposal(uint256 id) private view returns (StoredProposal storage p) {
        if (id == 0 || id > proposalCount) revert ProposalNotFound(id);
        return _proposals[id];
    }

    function _state(StoredProposal storage p) private view returns (State) {
        if (p.outcome != State.Commit) return p.outcome;
        if (block.timestamp < p.commitEnd) return State.Commit;
        if (block.timestamp < p.revealEnd) return State.Reveal;
        if (p.analysis.completed) return State.AwaitingFinalization;
        if (block.timestamp >= p.analysisEnd) return State.Expired;
        return State.AwaitingAnalysis;
    }

    function _requireState(StoredProposal storage p, State expected) private view {
        State actual = _state(p);
        if (actual != expected) revert WrongPhase(expected, actual);
    }

    /// @notice Effective proposal state, including time-dependent phases.
    function state(uint256 id) external view returns (State) { return _state(_proposal(id)); }

    /// @notice Read the details of one proposal. Use state(id) for the effective phase.
    function getProposal(uint256 id) external view returns (Proposal memory) { return _asProposal(_proposal(id)); }

    /// @dev Expand packed storage into the public proposal tuple.
    function _asProposal(StoredProposal storage p) private view returns (Proposal memory result) {
        result.proposer = p.proposer;
        result.recipient = p.recipient;
        result.amount = p.amount;
        result.snapshotBlock = p.snapshotBlock;
        result.commitEnd = p.commitEnd;
        result.revealEnd = p.revealEnd;
        result.analysisEnd = p.analysisEnd;
        result.readyAt = p.readyAt;
        result.quorum = p.quorum;
        result.rawFor = p.rawFor;
        result.rawAgainst = p.rawAgainst;
        result.adjustedFor = p.adjustedFor;
        result.adjustedAgainst = p.adjustedAgainst;
        result.revealedCount = p.revealedCount;
        result.modelVersion = p.modelVersion;
        result.analysis = p.analysis;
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

    /// @notice Read the commitment, reveal flag, direction and original weight.
    function getBallot(uint256 id, address voter) external view returns (Ballot memory) {
        _proposal(id);
        StoredBallot storage b = _ballots[id][voter];
        return Ballot(b.commitment, b.revealed, b.support, b.weight);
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
        StoredBallot storage ballot = _ballots[id][msg.sender];
        if (ballot.commitment != bytes32(0)) revert AlreadyCommitted();
        if (token.balanceAt(msg.sender, p.snapshotBlock) == 0) revert NoVotingWeight();
        ballot.commitment = commitment;
        emit VoteCommitted(id, msg.sender, commitment);
    }

    /// @notice Reveal an earlier commitment once; tally the snapshot balance.
    function revealVote(uint256 id, bool support, bytes32 salt) external {
        StoredProposal storage p = _proposal(id);
        _requireState(p, State.Reveal);
        StoredBallot storage ballot = _ballots[id][msg.sender];
        if (ballot.commitment == bytes32(0)) revert MissingCommitment();
        if (ballot.revealed) revert AlreadyRevealed();
        if (ballot.commitment != commitmentHash(id, msg.sender, support, salt)) revert CommitmentMismatch();
        uint256 weight = token.balanceAt(msg.sender, p.snapshotBlock);
        ballot.revealed = true;
        ballot.support = support;
        ballot.weight = SafeCast.toUint208(weight);
        ++p.revealedCount;
        if (support) {
            p.rawFor += weight;
            p.adjustedFor += weight;
        } else {
            p.rawAgainst += weight;
            p.adjustedAgainst += weight;
        }
        emit VoteRevealed(id, msg.sender, support, weight);
    }

    modifier onlyCurrentOracle() {
        if (msg.sender != currentOracle) revert InvalidOracle();
        _checkRole(ORACLE_ROLE);
        _;
    }

    /// @notice Register the immutable analysis header for this proposal before its analysis deadline.
    /// @dev dataHash and reportHash are SHA-256 of exact off-chain bytes; marksHash commits to ordered marks.
    function beginAnalysis(uint256 id, bytes32 version, bytes32 dataHash, bytes32 reportHash,
        bytes32 marksHash, uint256 count) external onlyCurrentOracle whenNotPaused
    {
        StoredProposal storage p = _proposal(id);
        _requireState(p, State.AwaitingAnalysis);
        Analysis storage a = p.analysis;
        if (a.started) revert AnalysisAlreadyStarted();
        if (version != p.modelVersion) revert VersionMismatch();
        if (dataHash == bytes32(0) || reportHash == bytes32(0) || marksHash == bytes32(0) || count > p.revealedCount)
            revert InvalidAnalysis();
        a.dataHash = dataHash;
        a.reportHash = reportHash;
        a.marksHash = marksHash;
        a.expectedCount = count;
        a.rollingHash = keccak256(abi.encode(block.chainid, address(this), id, version, dataHash, reportHash, count));
        a.started = true;
        emit AnalysisStarted(id, version, dataHash, reportHash, marksHash, count);
    }

    /// @notice Apply up to 30 ordered marks atomically, only to distinct revealed voters.
    /// @dev The registry rejects repeat marks even when the supplied group ID changes.
    function submitMarks(uint256 id, address[] calldata voters, bytes32[] calldata groupIds)
        external onlyCurrentOracle whenNotPaused
    {
        StoredProposal storage p = _proposal(id);
        _requireState(p, State.AwaitingAnalysis);
        Analysis storage a = p.analysis;
        if (!a.started) revert AnalysisNotStarted();
        uint256 length = voters.length;
        if (length == 0 || length > MAX_MARKS_BATCH || length != groupIds.length ||
            length > a.expectedCount - a.appliedCount) revert InvalidBatch();
        // Persist the ordered prefix once per successful batch, alongside its length.
        bytes32 digest = a.rollingHash;
        for (uint256 i; i < length; ++i) {
            address voter = voters[i];
            bytes32 groupId = groupIds[i];
            _applyMark(id, p, voter, groupId);
            digest = keccak256(abi.encode(digest, voter, groupId));
        }
        a.rollingHash = digest;
        a.appliedCount += length;
    }

    function _applyMark(uint256 id, StoredProposal storage p, address voter, bytes32 groupId) private {
        if (voter == address(0) || groupId == bytes32(0)) revert InvalidFlag();
        StoredBallot storage b = _ballots[id][voter];
        if (!b.revealed) revert VoteNotRevealed();
        registry.recordFlag(id, voter, groupId);
        uint256 oldWeight = b.weight;
        uint256 newWeight = oldWeight / 4;
        uint256 reduction = oldWeight - newWeight;
        if (b.support) p.adjustedFor -= reduction;
        else p.adjustedAgainst -= reduction;
        emit VoteAdjusted(id, voter, groupId, b.support, oldWeight, newWeight);
    }

    /// @notice Close a complete analysis (including a valid empty result) strictly before analysisEnd.
    function completeAnalysis(uint256 id) external onlyCurrentOracle whenNotPaused {
        StoredProposal storage p = _proposal(id);
        _requireState(p, State.AwaitingAnalysis);
        Analysis storage a = p.analysis;
        if (!a.started) revert AnalysisNotStarted();
        if (a.appliedCount != a.expectedCount) revert IncompleteAnalysis();
        if (a.rollingHash != a.marksHash) revert MarksHashMismatch();
        a.completed = true;
        emit AnalysisCompleted(id, a.appliedCount, p.adjustedFor, p.adjustedAgainst);
    }

    /// @notice Finalize only after complete analysis. Use adjusted tallies and the original quorum.
    function finalize(uint256 id) external {
        StoredProposal storage p = _proposal(id);
        _requireState(p, State.AwaitingFinalization);
        bool passed = p.adjustedFor + p.adjustedAgainst >= p.quorum && p.adjustedFor > p.adjustedAgainst;
        p.outcome = passed ? State.Queued : State.Rejected;
        if (passed) p.readyAt = SafeCast.toUint64(block.timestamp + timelock);
        emit ProposalFinalized(id, passed, p.adjustedFor, p.adjustedAgainst, p.readyAt);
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

    /// @notice Atomically rotate the sole oracle; an existing analysis header remains unchanged.
    function replaceOracle(address next) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (next == address(0) || next == currentOracle) revert InvalidOracle();
        address previous = currentOracle;
        _revokeRole(ORACLE_ROLE, previous);
        currentOracle = next;
        _grantRole(ORACLE_ROLE, next);
        emit OracleReplaced(previous, next);
    }

    /// @notice Grant ordinary roles; the oracle role is managed only by replaceOracle.
    function grantRole(bytes32 role, address account) public override {
        if (role == ORACLE_ROLE) revert ManagedOracleRole();
        super.grantRole(role, account);
    }

    /// @notice Revoke ordinary roles; rotate the oracle through replaceOracle instead.
    function revokeRole(bytes32 role, address account) public override {
        if (role == ORACLE_ROLE) revert ManagedOracleRole();
        super.revokeRole(role, account);
    }

    /// @notice Pause creation, analysis and execution, not voting or finalization.
    function pause() external onlyRole(PAUSER_ROLE) { _pause(); }
    /// @notice Resume creation and execution.
    function unpause() external onlyRole(PAUSER_ROLE) { _unpause(); }
}
