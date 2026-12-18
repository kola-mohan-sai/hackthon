# AI-Powered Blockchain-Based Smart Lending & Financial Trust Platform

24-hour hackathon prototype. All data is synthetic; no real money, identity
documents, banking or credit-bureau services are used.

## Run it (2 commands, no installs needed — Python 3 only)

```bash
python3 ml/train_model.py   # trains the AI/ML risk model, prints accuracy
python3 app.py              # open http://localhost:8000
```

Demo logins: `borrower@demo.com / demo123` and `lender@demo.com / demo123`
(or register your own borrower/lender accounts).

## Demo flow for judges (5 minutes)
1. Login as borrower → submit loan application → AI shows Low/Medium/High
   risk with probabilities and explanation factors.
2. Upload a sample agreement (any text/PDF file) → get its CID → retrieve it
   back by CID (content-addressed decentralized storage, IPFS-equivalent).
3. Login as lender → Approve → Disburse (smart-contract rules) → Repay part
   amount. Try repaying more than outstanding, or disbursing before approval,
   to show the failed/invalid condition.
4. View & Verify Ledger → every event is a hash-linked block. Click
   "Demo: Tamper a Record" → verification fails and shows the broken block.

## The five mandatory components
| Component | Where | Evidence |
|---|---|---|
| Digital identity | `app.py: make_identity` | DID + HMAC-signed proof, borrower/lender roles |
| Blockchain | `app.py: add_block/verify_ledger` | Hash-linked ledger, tamper detection |
| Smart contract | `contracts/LoanContract.sol` + simulation in `app.py` | Approve/disburse/repay rules, valid + invalid cases |
| AI/ML | `ml/train_model.py` | Softmax logistic regression trained on 1,600 synthetic samples, test accuracy printed, explanation factors |
| Decentralized storage | `app.py: store_document` | CID = content hash, upload + retrieval with integrity check |

## Architecture
Browser (static/index.html) → Python API (app.py) → ML model (ml/model.json),
hash-linked ledger, smart-contract rules, content-addressed document store
(storage/). Solidity contract in contracts/ is the on-chain version of the
same lifecycle rules, deployable on Hardhat/testnet.

## Known limitations
- In-memory demo store (resets on restart); use a database for production.
- Document store is a local IPFS-equivalent; swap in Pinata/IPFS API for a
  public network. Ledger is a local hash chain; anchor hashes on a testnet
  for public verifiability.
- ML model is trained on synthetic data for demonstration only — not a real
  credit decision, and not claimed to be fair or production-ready.

## Email registration + persistent data + deployment
- Register with email -> 6-digit verification code -> Verify Email -> Login.
  Real email is sent when SMTP_HOST / SMTP_USER / SMTP_PASS environment
  variables are set (e.g. Gmail SMTP with an App Password). Without SMTP,
  demo mode shows the code on screen so judges can still complete the flow.
- All data (users, loans, blockchain ledger, documents) is saved in
  `data.db` (SQLite) and survives server restart.
- Deploy free on Render: push this folder to GitHub, then Render ->
  New Web Service -> connect repo. `render.yaml` and `Procfile` are included;
  set SMTP_USER and SMTP_PASS in Render environment settings.
  (Also works on Railway / any Python host: start command `python3 app.py`.)

## MongoDB Atlas + Render (free, data survives restarts)
Render's free filesystem resets, so SQLite alone would lose data there.
This version uses MongoDB automatically when `MONGODB_URI` is set, and
falls back to local SQLite when it is not.

1. MongoDB Atlas: create M0 Free cluster -> Database Access user ->
   Network Access: allow `0.0.0.0/0` -> Connect -> Drivers -> copy URI.
2. Push this folder to GitHub.
3. Render: New -> Blueprint (or Web Service) -> connect the repo.
   `render.yaml` sets the build/start commands.
4. In Render -> Environment, add `MONGODB_URI`, `SMTP_USER`, `SMTP_PASS`
   (see `.env.example`). Never paste these values into chat or GitHub.
5. After deploy, open `https://<your-app>.onrender.com/api/health`.
   It should say `"database": "mongodb"` and `"email_configured": true`.
