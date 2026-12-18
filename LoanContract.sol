// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/// @title LoanContract - simulated loan lifecycle for hackathon demo.
/// Deploy on a local Hardhat network or a testnet only. No real funds.
contract LoanContract {
    enum Status { Pending, Approved, Rejected, Disbursed, Repaying, Closed }
    struct Loan {
        address borrower;
        uint256 amount;
        uint256 outstanding;
        Status status;
        string documentCid; // IPFS CID of the loan agreement
    }
    address public lender;
    mapping(uint256 => Loan) public loans;
    uint256 public loanCount;

    event LoanCreated(uint256 id, address borrower, uint256 amount);
    event LoanApproved(uint256 id);
    event LoanDisbursed(uint256 id, uint256 amount);
    event Repayment(uint256 id, uint256 amount, uint256 outstanding);

    constructor() { lender = msg.sender; }
    modifier onlyLender() { require(msg.sender == lender, "Only lender"); _; }

    function createLoan(uint256 amount, string calldata cid) external returns (uint256) {
        require(amount > 0, "Amount must be positive");
        uint256 id = ++loanCount;
        loans[id] = Loan(msg.sender, amount, 0, Status.Pending, cid);
        emit LoanCreated(id, msg.sender, amount);
        return id;
    }
    function approve(uint256 id) external onlyLender {
        require(loans[id].status == Status.Pending, "Not pending");
        loans[id].status = Status.Approved;
        emit LoanApproved(id);
    }
    function disburse(uint256 id) external onlyLender {
        Loan storage l = loans[id];
        require(l.status == Status.Approved, "Not approved"); // invalid-condition demo
        l.status = Status.Disbursed;
        l.outstanding = l.amount;
        emit LoanDisbursed(id, l.amount);
    }
    function repay(uint256 id, uint256 amount) external {
        Loan storage l = loans[id];
        require(l.status == Status.Disbursed || l.status == Status.Repaying, "Not disbursed");
        require(amount > 0 && amount <= l.outstanding, "Invalid repayment amount");
        l.outstanding -= amount;
        l.status = l.outstanding == 0 ? Status.Closed : Status.Repaying;
        emit Repayment(id, amount, l.outstanding);
    }
}
