// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Test} from "forge-std/Test.sol";
import {IAccessControl} from "@openzeppelin/contracts/access/IAccessControl.sol";
import {SybilRegistry} from "../../src/SybilRegistry.sol";

contract RegistryTest is Test {
    SybilRegistry internal registry;
    address internal constant VOTER = address(0xB0B);
    bytes32 internal constant V1 = "model-v1";
    bytes32 internal constant GROUP = "group-A";

    function setUp() public {
        registry = new SybilRegistry(address(this));
    }

    function testBindingRequiresContractAndCannotBeReplaced() public {
        vm.expectRevert(SybilRegistry.InvalidAddress.selector);
        new SybilRegistry(address(0));
        vm.expectRevert(SybilRegistry.InvalidAddress.selector);
        registry.bindGovernance(VOTER);
        vm.expectEmit(address(registry));
        emit SybilRegistry.GovernanceBound(address(this));
        registry.bindGovernance(address(this));
        vm.expectRevert(SybilRegistry.GovernanceAlreadyBound.selector);
        registry.bindGovernance(address(registry));
        assertEq(registry.governance(), address(this));
    }

    function testModelAdministrationRequiresAdmin() public {
        bytes memory denied =
            abi.encodeWithSelector(IAccessControl.AccessControlUnauthorizedAccount.selector, VOTER, bytes32(0));
        vm.startPrank(VOTER);
        vm.expectRevert(denied);
        registry.registerModel(V1, bytes32("artifact"));
        vm.expectRevert(denied);
        registry.setActiveModelVersion(V1);
        vm.expectRevert(denied);
        registry.bindGovernance(address(this));
        vm.stopPrank();
        assertEq(registry.activeModelVersion(), bytes32(0));
        assertEq(registry.modelHash(V1), bytes32(0));
    }

    function testInvalidModelsAndUnknownVersionAreRejected() public {
        vm.expectRevert(SybilRegistry.InvalidModel.selector);
        registry.registerModel(0, bytes32("artifact"));
        vm.expectRevert(SybilRegistry.InvalidModel.selector);
        registry.registerModel(V1, 0);
        vm.expectRevert(SybilRegistry.UnknownModel.selector);
        registry.setActiveModelVersion(V1);
        assertEq(registry.activeModelVersion(), bytes32(0));
    }

    function testRegistrationAndActivationAreSeparateEvents() public {
        bytes32 digest = sha256("v1");
        vm.expectEmit(address(registry));
        emit SybilRegistry.ModelRegistered(V1, digest);
        registry.registerModel(V1, digest);
        assertEq(registry.activeModelVersion(), bytes32(0));
        vm.expectEmit(address(registry));
        emit SybilRegistry.ActiveModelChanged(V1);
        registry.setActiveModelVersion(V1);
        assertEq(registry.activeModelVersion(), V1);
        assertEq(registry.modelHash(V1), digest);
    }

    function testInvalidFlagsAreNeverRecorded() public {
        registry.bindGovernance(address(this));
        vm.expectRevert(SybilRegistry.InvalidFlag.selector);
        registry.recordFlag(0, VOTER, GROUP);
        vm.expectRevert(SybilRegistry.InvalidFlag.selector);
        registry.recordFlag(1, address(0), GROUP);
        vm.expectRevert(SybilRegistry.InvalidFlag.selector);
        registry.recordFlag(1, VOTER, 0);
        assertEq(registry.getGroup(1, VOTER), bytes32(0));
    }

    function testGroupIsUniqueWithinOneProposalOnly() public {
        registry.bindGovernance(address(this));
        vm.expectEmit(address(registry));
        emit SybilRegistry.AddressFlagged(1, VOTER, GROUP);
        registry.recordFlag(1, VOTER, GROUP);
        vm.expectRevert(abi.encodeWithSelector(SybilRegistry.DuplicateFlag.selector, 1, VOTER));
        registry.recordFlag(1, VOTER, "group-B");
        registry.recordFlag(2, VOTER, "group-B");
        assertEq(registry.getGroup(1, VOTER), GROUP);
        assertEq(registry.getGroup(2, VOTER), bytes32("group-B"));
    }
}
