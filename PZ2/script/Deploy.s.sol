// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Script} from "forge-std/Script.sol";
import {console2} from "forge-std/console2.sol";
import {GovernanceToken} from "../src/GovernanceToken.sol";
import {Treasury} from "../src/Treasury.sol";
import {DAOGovernance} from "../src/DAOGovernance.sol";

/// @notice Deploy and initialize the three production contracts on Anvil or Sepolia.
/// @dev Only public configuration is read here. Foundry handles the transaction signer.
contract Deploy is Script {
    struct Config {
        address deployer;
        address voter;
        uint256 supply;
        uint256 voterTokens;
        uint256 commitSeconds;
        uint256 revealSeconds;
        uint256 delaySeconds;
        uint256 treasuryWei;
    }

    function run() external {
        require(block.chainid == 31337 || block.chainid == 11155111, "Only Anvil or Sepolia");
        Config memory c = Config({
            deployer: vm.envAddress("DEPLOYER_ADDRESS"),
            voter: vm.envAddress("VOTER_ADDRESS"),
            supply: vm.envOr("INITIAL_SUPPLY", uint256(1000 ether)),
            voterTokens: vm.envOr("VOTER_TOKENS", uint256(400 ether)),
            commitSeconds: vm.envOr("COMMIT_SECONDS", uint256(180)),
            revealSeconds: vm.envOr("REVEAL_SECONDS", uint256(180)),
            delaySeconds: vm.envOr("TIMELOCK_SECONDS", uint256(60)),
            treasuryWei: vm.envOr("TREASURY_WEI", uint256(0.001 ether))
        });
        require(c.deployer != address(0) && c.voter != address(0)
            && c.deployer != c.voter, "Use two distinct accounts");
        require(c.voterTokens > 0 && c.voterTokens < c.supply, "Invalid token allocation");
        require(c.treasuryWei > 0, "Fund treasury");

        vm.startBroadcast(c.deployer);
        GovernanceToken token = new GovernanceToken(c.deployer, c.supply);
        Treasury treasury = new Treasury(c.deployer, c.deployer);
        DAOGovernance dao = new DAOGovernance(
            token, treasury, c.deployer, c.deployer, c.deployer,
            c.commitSeconds, c.revealSeconds, c.delaySeconds
        );
        treasury.bindGovernance(address(dao));
        require(token.transfer(c.voter, c.voterTokens), "Token transfer failed");
        treasury.deposit{value: c.treasuryWei}();
        vm.stopBroadcast();

        console2.log("Chain ID:", block.chainid);
        console2.log("GovernanceToken:", address(token));
        console2.log("Treasury:", address(treasury));
        console2.log("DAOGovernance:", address(dao));
        console2.log("Deployer:", c.deployer);
        console2.log("Second voter:", c.voter);
        console2.log("Treasury funding (wei):", c.treasuryWei);
    }
}
