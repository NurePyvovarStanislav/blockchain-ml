// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Test} from "forge-std/Test.sol";
import {Treasury} from "../src/Treasury.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";

/// @dev 1. Вразлива копія скарбниці (без nonReentrant та з оновленням стану ПІСЛЯ переказу)
contract VulnerableTreasury {
    uint256 public totalClaimable;
    mapping(address => uint256) public claimable;

    receive() external payable {}

    function reserve(address recipient, uint256 amount) external {
        claimable[recipient] += amount;
        totalClaimable += amount;
    }

    // Навмисно вразлива версія функції claim()
    function claim() external {
        uint256 amount = claimable[msg.sender];
        require(amount > 0, "NothingToClaim");

        // ПОМИЛКА: зовнішній виклик відбувається ДО обнулення балансу (порушення CEI)
        (bool success,) = payable(msg.sender).call{value: amount}("");
        require(success, "PaymentFailed");

        // Стан оновлюється занадто пізно
        claimable[msg.sender] = 0;
        totalClaimable -= amount;
    }
}

/// @dev Єдиний інтерфейс для тестування обох версій одним контрактом-атакуючим
interface IClaimableTreasury {
    function claim() external;
}

/// @dev 2. Контракт-одержувач, що виконує повторний вхід (Reentrancy) при отриманні ETH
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
        // Якщо на балансі скарбниці ще вистачає коштів на повторну виплату — викликаємо claim() знову
        if (address(target).balance >= stepAmount) {
            target.claim();
        }
    }
}

/// @dev Заглушка контракту голосування, щоб пройти перевірку target.code.length > 0 у bindGovernance()
contract MockGovernance {}

/// @dev 3. Порівняльні тести для Кроку 4
contract Step4ReentrancyTest is Test {
    address admin = address(0xA11CE);
    address pauser = address(0xB0B);
    address bob = address(0xD00D);
    address governance;

    function setUp() public {
        // Розгортаємо контракт-заглушку для коректної прив'язки до Treasury
        governance = address(new MockGovernance());
    }

    // ТЕСТ 1: Повторний вхід ВДАЄТЬСЯ на вразливій копії
    function test_ReentrancySucceedsOnVulnerableVersion() public {
        VulnerableTreasury vulnTreasury = new VulnerableTreasury();
        ReentrantReceiver receiver = new ReentrantReceiver(address(vulnTreasury));

        // Поповнюємо скарбницю на 1.00 ETH: 0.40 ETH для атакуючого та 0.60 ETH для Боба
        vm.deal(address(vulnTreasury), 1.00 ether);
        vulnTreasury.reserve(address(receiver), 0.40 ether);
        vulnTreasury.reserve(bob, 0.60 ether);

        // Запускаємо виведення: замість належних 0.40 ETH контракт забирає 0.80 ETH (включно з чужими коштами)
        receiver.executeWithdraw(0.40 ether);

        assertEq(address(receiver).balance, 0.80 ether, "Receiver drained extra funds");
        assertEq(address(vulnTreasury).balance, 0.20 ether, "Treasury lost Bob's reserved funds");
    }

    // ТЕСТ 2: Той самий повторний вхід ПРОВАЛЮЄТЬСЯ на захищеному контракті Treasury
    function test_ReentrancyFailsOnProtectedTreasury() public {
        Treasury safeTreasury = new Treasury(admin, pauser);
        vm.prank(admin);
        safeTreasury.bindGovernance(governance);

        ReentrantReceiver receiver = new ReentrantReceiver(address(safeTreasury));

        // Поповнюємо захищену скарбницю на 1.00 ETH та створюємо ті самі резерви
        vm.deal(address(this), 1.00 ether);
        safeTreasury.deposit{value: 1.00 ether}();

        vm.startPrank(governance);
        safeTreasury.reservePayment(1, address(receiver), 0.40 ether);
        safeTreasury.reservePayment(2, bob, 0.60 ether);
        vm.stopPrank();

        // Очікуємо, що при спробі повторного входу спрацює захист ReentrancyGuard
        vm.expectRevert(Treasury.PaymentFailed.selector);
        receiver.executeWithdraw(0.40 ether);

        // Увесь 1.00 ETH залишився у повній безпеці на балансі скарбниці
        assertEq(address(receiver).balance, 0 ether);
        assertEq(address(safeTreasury).balance, 1.00 ether);
    }
}
