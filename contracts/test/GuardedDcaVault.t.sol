// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

import {GuardedDcaVault, IERC20Like, ISaucerSwapV2Router} from "../src/GuardedDcaVault.sol";

interface Vm {
    function deal(address who, uint256 newBalance) external;
    function prank(address who) external;
    function warp(uint256 newTimestamp) external;
    function expectRevert(bytes4 selector) external;
    function etch(address target, bytes calldata code) external;
}

contract MockToken is IERC20Like {
    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;
    uint8 public constant decimals = 6;

    function mint(address to, uint256 amount) external { balanceOf[to] += amount; }
    function associate() external pure returns (int64) { return 22; }
    function approve(address spender, uint256 amount) external returns (bool) {
        allowance[msg.sender][spender] = amount;
        return true;
    }
    function transfer(address to, uint256 amount) external returns (bool) {
        require(balanceOf[msg.sender] >= amount, "balance");
        balanceOf[msg.sender] -= amount;
        balanceOf[to] += amount;
        return true;
    }
}

contract MockHTS {
    function associateToken(address account, address token) external pure returns (int64) {
        require(account != address(0) && token != address(0), "invalid association");
        return 22;
    }
}

contract MockHTSAlreadyAssociated {
    function associateToken(address, address) external pure returns (int64) {
        return 194;
    }
}

/// @dev Output is quoted in SAUCE raw (6 dec) per whole HBAR, matching the on-chain guardrail.
contract MockRouter is ISaucerSwapV2Router {
    MockToken public immutable token;
    uint256 public saucePerHbar = 50_000_000;
    bool public shouldRevert;
    bytes public lastPath;
    uint256 public lastAmountOutMinimum;

    constructor(MockToken token_) { token = token_; }
    function setShouldRevert(bool value) external { shouldRevert = value; }

    function multicall(bytes[] calldata data) external payable returns (bytes[] memory results) {
        require(!shouldRevert, "router revert");
        require(data.length == 2, "calls");
        require(msg.value > 0, "no value");
        ExactInputParams memory p = abi.decode(data[0][4:], (ExactInputParams));
        require(p.path.length == 43, "p-len");
        require(p.deadline >= block.timestamp, "p-deadline");
        require(p.amountIn == msg.value, "p-value"); // both tinybar inside the EVM
        require(p.recipient == msg.sender, "p-recipient");
        uint256 out = (p.amountIn * saucePerHbar) / 1e8; // tinybar in, SAUCE raw out
        require(out >= p.amountOutMinimum, "slippage");
        token.mint(msg.sender, out); // the vault verifies by balance delta
        lastPath = p.path;
        lastAmountOutMinimum = p.amountOutMinimum;
        results = new bytes[](2);
        results[0] = abi.encode(out);
    }

    function exactInput(ExactInputParams calldata) external payable returns (uint256) {}
    function refundETH() external payable {}
}

contract GuardedDcaVaultTest {
    Vm internal constant vm = Vm(address(uint160(uint256(keccak256("hevm cheat code")))));
    MockToken internal token;
    MockRouter internal router;
    GuardedDcaVault internal vault;
    address internal operator = address(0xBEEF);

    // Hedera testnet units: HBAR is 8 decimals (tinybar), SAUCE is 6.
    uint256 internal constant ONE_HBAR = 1e8;
    uint256 internal constant FIVE_HBAR = 5e8;
    uint256 internal constant MIN_RATE = 50_000_000; // 50 SAUCE per HBAR floor

    function setUp() public {
        token = new MockToken();
        router = new MockRouter(token);
        vault = new GuardedDcaVault(address(router), address(0x1111), address(token), 3000);
        MockHTS hts = new MockHTS();
        vm.etch(address(0x167), address(hts).code);
        vault.associateOutputToken();
        vm.deal(address(this), FIVE_HBAR);
        vault.deposit{value: FIVE_HBAR}();
        vault.configure(operator, FIVE_HBAR, ONE_HBAR, ONE_HBAR / 10, MIN_RATE, 1 days, 0);
    }

    function path() internal view returns (bytes memory) {
        return abi.encodePacked(address(0x1111), uint24(3000), address(token));
    }

    function testExecuteWithinBudgetAndEmitsAccounting() public {
        setUp();
        vm.prank(operator);
        vault.execute(keccak256("decision-1"), path(), ONE_HBAR, 50_000_000, block.timestamp + 60);
        assertEq(vault.spent(), ONE_HBAR);
        assertEq(token.balanceOf(address(vault)), 50_000_000);
        assertTrue(vault.consumed(keccak256("decision-1")));
    }

    function testRejectsDuplicateDecision() public {
        setUp();
        bytes32 id = keccak256("duplicate");
        vm.prank(operator);
        vault.execute(id, path(), ONE_HBAR, 50_000_000, block.timestamp + 60);
        vm.expectRevert(GuardedDcaVault.DecisionAlreadyConsumed.selector);
        vm.prank(operator);
        vault.execute(id, path(), ONE_HBAR, 50_000_000, block.timestamp + 60);
    }

    function testRejectsBudgetAndPathViolations() public {
        setUp();
        vm.expectRevert(GuardedDcaVault.BudgetExceeded.selector);
        vm.prank(operator);
        vault.execute(keccak256("too-much"), path(), ONE_HBAR + 1, 50_000_000, block.timestamp + 60);

        vm.expectRevert(GuardedDcaVault.InvalidPath.selector);
        vm.prank(operator);
        vault.execute(keccak256("bad-path"), abi.encodePacked(address(0x9999), uint24(3000), address(token)), ONE_HBAR, 50_000_000, block.timestamp + 60);

        vm.expectRevert(GuardedDcaVault.InvalidPath.selector);
        vm.prank(operator);
        vault.execute(keccak256("bad-fee"), abi.encodePacked(address(0x1111), uint24(500), address(token)), ONE_HBAR, 50_000_000, block.timestamp + 60);

        vm.expectRevert(GuardedDcaVault.InvalidPath.selector);
        vm.prank(operator);
        vault.execute(keccak256("wrong-output"), abi.encodePacked(address(0x1111), uint24(3000), address(0x3333)), ONE_HBAR, 50_000_000, block.timestamp + 60);

        vm.expectRevert(GuardedDcaVault.MinOutputTooLow.selector);
        vm.prank(operator);
        vault.execute(keccak256("too-little"), path(), ONE_HBAR, 1, block.timestamp + 60);
    }

    function testRejectsWeakFloorExpiredAndUnauthorized() public {
        setUp();
        vm.expectRevert(GuardedDcaVault.MinOutputTooLow.selector);
        vm.prank(operator);
        vault.execute(keccak256("weak-floor"), path(), ONE_HBAR, 49_999_999, block.timestamp + 60);

        vm.expectRevert(GuardedDcaVault.Unauthorized.selector);
        vault.execute(keccak256("wrong-operator"), path(), ONE_HBAR, 50_000_000, block.timestamp + 60);

        vm.warp(block.timestamp + 2 days);
        vm.expectRevert(GuardedDcaVault.SessionExpired.selector);
        vm.prank(operator);
        vault.execute(keccak256("expired"), path(), ONE_HBAR, 50_000_000, block.timestamp + 60);
    }

    function testRevocationStopsExecutionAndOwnerCanWithdraw() public {
        setUp();
        vault.revoke();
        vm.expectRevert(GuardedDcaVault.SessionRevoked.selector);
        vm.prank(operator);
        vault.execute(keccak256("revoked"), path(), ONE_HBAR, 50_000_000, block.timestamp + 60);
        uint256 beforeBalance = address(this).balance;
        vault.withdraw(1e8); // 1 HBAR in tinybar
        assertEq(address(this).balance, beforeBalance + 1e8);
    }

    function testRateFloorScalesWithHederaDecimals() public {
        setUp();
        // 0.1 HBAR at the 50 SAUCE/HBAR floor = 5 SAUCE raw. One raw unit below must revert.
        vm.expectRevert(GuardedDcaVault.MinOutputTooLow.selector);
        vm.prank(operator);
        vault.execute(keccak256("below-floor"), path(), ONE_HBAR / 10, 4_999_999, block.timestamp + 60);

        vm.prank(operator);
        vault.execute(keccak256("at-floor"), path(), ONE_HBAR / 10, 5_000_000, block.timestamp + 60);
        assertEq(token.balanceOf(address(vault)), 5_000_000);
    }

    function testAssociationAcceptsAlreadyAssociatedResponse() public {
        setUp();
        MockHTSAlreadyAssociated hts = new MockHTSAlreadyAssociated();
        vm.etch(address(0x167), address(hts).code);
        vault.associateOutputToken();
    }

    function testCooldownBlocksBackToBackTrades() public {
        setUp();
        vault.configure(operator, FIVE_HBAR, ONE_HBAR, ONE_HBAR / 10, MIN_RATE, 1 days, 60);
        vm.prank(operator);
        vault.execute(keccak256("first"), path(), ONE_HBAR, 50_000_000, block.timestamp + 60);

        vm.expectRevert(GuardedDcaVault.InvalidDeadline.selector);
        vm.prank(operator);
        vault.execute(keccak256("too-soon"), path(), ONE_HBAR, 50_000_000, block.timestamp + 60);

        vm.warp(block.timestamp + 61);
        vm.prank(operator);
        vault.execute(keccak256("after-cooldown"), path(), ONE_HBAR, 50_000_000, block.timestamp + 120);
        assertEq(vault.spent(), 2 * ONE_HBAR);
    }

    receive() external payable {}

    function assertEq(uint256 left, uint256 right) internal pure { require(left == right, "assertEq"); }
    function assertEq(address left, address right) internal pure { require(left == right, "assertEq address"); }
    function assertTrue(bool value) internal pure { require(value, "assertTrue"); }
}
