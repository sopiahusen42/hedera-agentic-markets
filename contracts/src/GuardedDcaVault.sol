// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

interface IERC20Like {
    function balanceOf(address account) external view returns (uint256);
}

interface IHederaTokenService {
    function associateToken(address account, address token) external returns (int64 responseCode);
}

interface ISaucerSwapV2Router {
    struct ExactInputParams {
        bytes path;
        address recipient;
        uint256 deadline;
        uint256 amountIn;
        uint256 amountOutMinimum;
    }

    function exactInput(ExactInputParams calldata params) external payable returns (uint256 amountOut);
    function refundETH() external payable;
    function multicall(bytes[] calldata data) external payable returns (bytes[] memory results);
}

/// @title GuardedDcaVault
/// @notice A narrow, owner-funded Hedera DeFi execution boundary for an AI decision loop.
/// @dev The agent can select only a bounded HBAR amount and a fixed WHBAR/SAUCE route.
contract GuardedDcaVault {
    error Unauthorized();
    error InvalidAddress();
    error InvalidPath();
    error InvalidFee();
    error InvalidAmount();
    error InvalidDeadline();
    error MinOutputTooLow();
    error BudgetExceeded();
    error SessionExpired();
    error SessionRevoked();
    error DecisionAlreadyConsumed();
    error RouterFailed();
    error OutputDeltaMissing();
    error AssociationFailed();
    error TransferFailed();

    event Deposited(address indexed from, uint256 amount);
    event OutputTokenAssociated(address indexed token, int64 responseCode);
    event SessionConfigured(address indexed operator, uint256 budget, uint256 perTradeCap, uint256 minTrade, uint256 minRate, uint256 expiresAt, uint256 cooldown);
    event DecisionExecuted(bytes32 indexed decisionId, uint256 amountIn, uint256 amountOut, uint256 minOutput, uint256 spentAfter, uint256 executedAt);
    event Revoked(uint256 at);
    event Withdrawn(address indexed to, uint256 amount);

    address public immutable owner;
    address public immutable router;
    address public immutable whbar;
    address public immutable outputToken;
    uint24 public immutable fee;
    address internal constant HTS_PRECOMPILE = address(0x167);

    address public operator;
    uint256 public budget;
    uint256 public perTradeCap;
    uint256 public minTrade;
    uint256 public minRate;
    uint256 public expiresAt;
    uint256 public cooldown;
    uint256 public lastExecutionAt;
    uint256 public spent;
    bool public revoked;
    mapping(bytes32 => bool) public consumed;

    modifier onlyOwner() {
        if (msg.sender != owner) revert Unauthorized();
        _;
    }

    modifier onlyOperator() {
        if (msg.sender != operator) revert Unauthorized();
        _;
    }

    constructor(address router_, address whbar_, address outputToken_, uint24 fee_) {
        if (router_ == address(0) || whbar_ == address(0) || outputToken_ == address(0)) revert InvalidAddress();
        if (fee_ == 0) revert InvalidFee();
        owner = msg.sender;
        router = router_;
        whbar = whbar_;
        outputToken = outputToken_;
        fee = fee_;
    }

    receive() external payable {
        emit Deposited(msg.sender, msg.value);
    }

    function deposit() external payable {
        if (msg.value == 0) revert InvalidAmount();
        emit Deposited(msg.sender, msg.value);
    }

    function associateOutputToken() external onlyOwner {
        int64 code = IHederaTokenService(HTS_PRECOMPILE).associateToken(address(this), outputToken);
        if (code != 22 && code != 194) revert AssociationFailed();
        emit OutputTokenAssociated(outputToken, code);
    }

    function configure(
        address operator_,
        uint256 budget_,
        uint256 perTradeCap_,
        uint256 minTrade_,
        uint256 minRate_,
        uint256 expiresAt_,
        uint256 cooldown_
    ) external onlyOwner {
        if (operator_ == address(0) || budget_ == 0 || perTradeCap_ == 0 || minTrade_ == 0 || minRate_ == 0) revert InvalidAmount();
        if (perTradeCap_ > budget_ || minTrade_ > perTradeCap_ || expiresAt_ <= block.timestamp) revert InvalidDeadline();
        operator = operator_;
        budget = budget_;
        perTradeCap = perTradeCap_;
        minTrade = minTrade_;
        minRate = minRate_;
        expiresAt = expiresAt_;
        cooldown = cooldown_;
        revoked = false;
        emit SessionConfigured(operator_, budget_, perTradeCap_, minTrade_, minRate_, expiresAt_, cooldown_);
    }

    function execute(
        bytes32 decisionId,
        bytes calldata path,
        uint256 amountIn,
        uint256 amountOutMinimum,
        uint256 deadline
    ) external onlyOperator returns (uint256 amountOut) {
        if (revoked) revert SessionRevoked();
        if (block.timestamp > expiresAt) revert SessionExpired();
        if (consumed[decisionId]) revert DecisionAlreadyConsumed();
        if (amountIn < minTrade || amountIn > perTradeCap || spent + amountIn > budget) revert BudgetExceeded();
        if (deadline < block.timestamp || deadline > block.timestamp + 15 minutes) revert InvalidDeadline();
        if (amountOutMinimum < (amountIn * minRate) / 1e8) revert MinOutputTooLow();
        if (path.length != 43) revert InvalidPath();
        if (address(bytes20(path[0:20])) != whbar) revert InvalidPath();
        if (uint24(bytes3(path[20:23])) != fee) revert InvalidPath();
        if (address(bytes20(path[23:43])) != outputToken) revert InvalidPath();
        if (cooldown != 0 && lastExecutionAt != 0 && block.timestamp < lastExecutionAt + cooldown) revert InvalidDeadline();

        consumed[decisionId] = true;
        uint256 beforeOutput = IERC20Like(outputToken).balanceOf(address(this));
        bytes[] memory calls = new bytes[](2);
        calls[0] = abi.encodeWithSelector(ISaucerSwapV2Router.exactInput.selector,
            ISaucerSwapV2Router.ExactInputParams({
                path: path,
                recipient: address(this),
                deadline: deadline,
                amountIn: amountIn,
                amountOutMinimum: amountOutMinimum
            }));
        calls[1] = abi.encodeWithSelector(ISaucerSwapV2Router.refundETH.selector);
        (bool ok, bytes memory reason) = router.call{value: amountIn}(
            abi.encodeWithSelector(ISaucerSwapV2Router.multicall.selector, calls));
        if (!ok) {
            consumed[decisionId] = false;
            if (reason.length > 0) {
                assembly { revert(add(reason, 0x20), mload(reason)) }
            }
            revert RouterFailed();
        }
        uint256 afterOutput = IERC20Like(outputToken).balanceOf(address(this));
        if (afterOutput <= beforeOutput) {
            consumed[decisionId] = false;
            revert OutputDeltaMissing();
        }
        amountOut = afterOutput - beforeOutput;
        if (amountOut < amountOutMinimum) {
            consumed[decisionId] = false;
            revert MinOutputTooLow();
        }
        spent += amountIn;
        lastExecutionAt = block.timestamp;
        emit DecisionExecuted(decisionId, amountIn, amountOut, amountOutMinimum, spent, block.timestamp);
    }

    function revoke() external onlyOwner {
        revoked = true;
        emit Revoked(block.timestamp);
    }

    function withdraw(uint256 amount) external onlyOwner {
        if (amount > address(this).balance) revert InvalidAmount();
        (bool ok,) = owner.call{value: amount}("");
        if (!ok) revert TransferFailed();
        emit Withdrawn(owner, amount);
    }
}
