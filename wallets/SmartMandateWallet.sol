// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title SmartMandateWallet (prototype, not audited)
/// @notice Minimal smart-wallet/session-key example for the Agent Mandate
/// platform. Owner keeps the main key. A delegated session key can only pay
/// trusted recipients within per-action/daily native-token limits before
/// expiry. Production should use an audited ERC-4337 account + delegation
/// framework rather than deploying this teaching contract with real funds.
contract SmartMandateWallet {
    address public owner;
    address public sessionKey;
    uint256 public maxPerActionWei;
    uint256 public dailyLimitWei;
    uint256 public expiry;
    uint256 public spendDay;
    uint256 public spentTodayWei;
    bool public paused;
    mapping(address => bool) public trustedRecipient;

    event SessionKeySet(address indexed sessionKey, uint256 expiry);
    event TrustedRecipientSet(address indexed recipient, bool trusted);
    event PausedSet(bool paused);
    event SessionPayment(address indexed recipient, uint256 amountWei);
    event OwnerWithdrawal(address indexed recipient, uint256 amountWei);

    modifier onlyOwner() {
        require(msg.sender == owner, "only owner");
        _;
    }

    constructor(
        address sessionKey_,
        uint256 maxPerActionWei_,
        uint256 dailyLimitWei_,
        uint256 expiry_
    ) {
        require(sessionKey_ != address(0), "session key required");
        require(maxPerActionWei_ > 0 && dailyLimitWei_ >= maxPerActionWei_, "bad limits");
        owner = msg.sender;
        sessionKey = sessionKey_;
        maxPerActionWei = maxPerActionWei_;
        dailyLimitWei = dailyLimitWei_;
        expiry = expiry_;
        spendDay = block.timestamp / 1 days;
    }

    receive() external payable {}

    function setSessionKey(address sessionKey_, uint256 expiry_) external onlyOwner {
        require(sessionKey_ != address(0), "session key required");
        sessionKey = sessionKey_;
        expiry = expiry_;
        emit SessionKeySet(sessionKey_, expiry_);
    }

    function revokeSessionKey() external onlyOwner {
        sessionKey = address(0);
        paused = true;
        emit PausedSet(true);
    }

    function setPaused(bool paused_) external onlyOwner {
        paused = paused_;
        emit PausedSet(paused_);
    }

    function setTrustedRecipient(address recipient, bool trusted) external onlyOwner {
        require(recipient != address(0), "recipient required");
        trustedRecipient[recipient] = trusted;
        emit TrustedRecipientSet(recipient, trusted);
    }

    function setLimits(uint256 maxPerActionWei_, uint256 dailyLimitWei_) external onlyOwner {
        require(maxPerActionWei_ > 0 && dailyLimitWei_ >= maxPerActionWei_, "bad limits");
        maxPerActionWei = maxPerActionWei_;
        dailyLimitWei = dailyLimitWei_;
    }

    /// @notice Session-key payment. In the full platform the MCP gateway
    /// calls this only after GenLayer ALLOW + one-time approval consume.
    function executeSessionPayment(address payable recipient, uint256 amountWei) external {
        require(msg.sender == sessionKey, "only session key");
        require(!paused, "paused");
        require(expiry == 0 || block.timestamp < expiry, "session expired");
        require(trustedRecipient[recipient], "recipient not trusted");
        require(amountWei > 0 && amountWei <= maxPerActionWei, "per-action limit");

        uint256 today = block.timestamp / 1 days;
        if (spendDay != today) {
            spendDay = today;
            spentTodayWei = 0;
        }
        require(spentTodayWei + amountWei <= dailyLimitWei, "daily limit");
        require(address(this).balance >= amountWei, "insufficient balance");

        spentTodayWei += amountWei;
        (bool ok, ) = recipient.call{value: amountWei}("");
        require(ok, "payment failed");
        emit SessionPayment(recipient, amountWei);
    }

    function ownerWithdraw(address payable recipient, uint256 amountWei) external onlyOwner {
        require(recipient != address(0), "recipient required");
        require(address(this).balance >= amountWei, "insufficient balance");
        (bool ok, ) = recipient.call{value: amountWei}("");
        require(ok, "withdrawal failed");
        emit OwnerWithdrawal(recipient, amountWei);
    }
}
