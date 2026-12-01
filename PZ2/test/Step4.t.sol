// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Test} from "forge-std/Test.sol";
import {Treasury} from "../src/Treasury.sol";

/// @dev 1. Вразлива копія скарбниці (без nonReentrant та з порушенням CEI)
contract VulnerableTreasury {
    uint256 public totalClaimable;
    mapping(address => uint256) public claimable;

    receive() external payable {}

    function reserve(address recipient, uint256 amount) external {
        claimable[recipient] += amount;
        totalClaimable += amount;
    }

    function claim() external {
        uint256 amount = claimable[msg.sender];
        require(amount > 0, "NothingToClaim");

        // ПОМИЛКА: зовнішній виклик виконується ДО обнулення балансу
        (bool success,) = payable(msg.sender).call{value: amount}("");
        require(success, "PaymentFailed");

        claimable[msg.sender] = 0;
        totalClaimable -= amount;
    }
}

/// @dev 2. Проміжна версія: БЕЗ nonReentrant, але з правильним порядком CEI
contract CeiOnlyTreasury {
    uint256 public totalClaimable;
    mapping(address => uint256) public claimable;

    receive() external payable {}

    function reserve(address recipient, uint256 amount) external {
        claimable[recipient] += amount;
        totalClaimable += amount;
    }

    function claim() external {
        uint256 amount = claimable[msg.sender];
        require(amount > 0, "NothingToClaim");

        // Правильний CEI: спочатку оновлюємо стан
        claimable[msg.sender] = 0;
        totalClaimable -= amount;

        // Потім робимо зовнішній виклик
        (bool success,) = payable(msg.sender).call{value: amount}("");
        require(success, "PaymentFailed");
    }
}

interface IClaimableTreasury {
    function claim() external;
}

/// @dev 3. Контракт-атакуючий, що виконує повторний вхід при отриманні ETH
contract ReentrantReceiver {
    IClaimableTreasury public target;
    uint256 public stepAmount;

    constructor(address _target) {
        target = IClaimableTreasury(_target);
    }

    function executeWithdraw(uint256 _stepAmount) external {
        stepAmount = _stepAmount;
        target.claim();
    }

    receive() external payable {
        // Глибина повторного входу обмежена перевіркою залишку на балансі скарбниці
        if (address(target).balance >= stepAmount) {
            target.claim();
        }
    }
}

contract MockGovernance {}

/// @dev 4. Порівняльні тести для Кроку 4
contract Step4Test is Test {
    address admin = address(0xA11CE);
    address pauser = address(0xB0B);
    address bob = address(0xD00D);
    address governance;

    function setUp() public {
        governance = address(new MockGovernance());
    }

    // ТЕСТ 1: Повторний вхід ВДАЄТЬСЯ на вразливій версії (ні CEI, ні nonReentrant)
    function test_ReentrancySucceedsOnVulnerableVersion() public {
        VulnerableTreasury vulnTreasury = new VulnerableTreasury();
        ReentrantReceiver receiver = new ReentrantReceiver(address(vulnTreasury));

        vm.deal(address(vulnTreasury), 1.00 ether);
        vulnTreasury.reserve(address(receiver), 0.40 ether);
        vulnTreasury.reserve(bob, 0.60 ether);

        receiver.executeWithdraw(0.40 ether);

        assertEq(address(receiver).balance, 0.80 ether, "Receiver drained extra funds");
        assertEq(address(vulnTreasury).balance, 0.20 ether, "Treasury became insolvent for Bob");
    }

    // ТЕСТ 2: Повторний вхід БЛОКУЄТЬСЯ самим лише патерном CEI (навіть без nonReentrant)
    function test_CeiAloneBlocksReentrancy() public {
        CeiOnlyTreasury ceiTreasury = new CeiOnlyTreasury();
        ReentrantReceiver receiver = new ReentrantReceiver(address(ceiTreasury));

        vm.deal(address(ceiTreasury), 1.00 ether);
        ceiTreasury.reserve(address(receiver), 0.40 ether);
        ceiTreasury.reserve(bob, 0.60 ether);

        // Вкладений claim() падає з "NothingToClaim", бо баланс вже 0; call повертає false -> "PaymentFailed"
        vm.expectRevert(bytes("PaymentFailed"));
        receiver.executeWithdraw(0.40 ether);

        assertEq(address(receiver).balance, 0 ether);
        assertEq(address(ceiTreasury).balance, 1.00 ether);
    }

    // ТЕСТ 3: Повторний вхід БЛОКУЄТЬСЯ в основному контракті Treasury (CEI + nonReentrant)
    function test_ReentrancyFailsOnProtectedTreasury() public {
        Treasury safeTreasury = new Treasury(admin, pauser);
        vm.prank(admin);
        safeTreasury.bindGovernance(governance);

        ReentrantReceiver receiver = new ReentrantReceiver(address(safeTreasury));

        vm.deal(address(this), 1.00 ether);
        safeTreasury.deposit{value: 1.00 ether}();

        vm.startPrank(governance);
        safeTreasury.reservePayment(1, address(receiver), 0.40 ether);
        safeTreasury.reservePayment(2, bob, 0.60 ether);
        vm.stopPrank();

        // Вкладений claim() падає з ReentrancyGuardReentrantCall(); call повертає false -> PaymentFailed()
        vm.expectRevert(Treasury.PaymentFailed.selector);
        receiver.executeWithdraw(0.40 ether);

        assertEq(address(receiver).balance, 0 ether);
        assertEq(address(safeTreasury).balance, 1.00 ether);
    }
}