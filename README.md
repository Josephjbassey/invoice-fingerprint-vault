# Invoice Fingerprint Vault

[![Network: Gno.land Onyx](https://img.shields.io/badge/Network-Gno.land%20Onyx-f59e0b?style=flat-square)](https://faucet.gno.land)
[![Gno Version](https://img.shields.io/badge/GnoVM-v1.8.0-indigo?style=flat-square)](https://github.com/gnolang/gno)
[![Framework](https://img.shields.io/badge/Backend-Django%206.1-emerald?style=flat-square)](https://www.djangoproject.com)
[![Wallet](https://img.shields.io/badge/Web3%20Wallet-Adena%20Native-orange?style=flat-square)](https://adena.app)
[![Tests](https://img.shields.io/badge/Unit%20Tests-22%2F22%20Passing-brightgreen?style=flat-square)](https://github.com)
[![Security](https://img.shields.io/badge/Security-Production%20Hardened-blue?style=flat-square)](#-security--developer-compliance)

A production-grade, decentralized **Bilateral Invoice & Proof-of-Existence Settlement Protocol** built for the **Gnome Tavern (Gno.land Hackathon 2026)**.

Invoice Fingerprint Vault transforms standard commercial documents (invoices, receipts, retainers, and contracts) into cryptographically verifiable, on-chain state agreements anchored to the **Gno.land testnet (`onyx-1`)**. Featuring dual-key AVL tree state trees (`byIssuer` and `byRecipient`), full agreement lifecycle management (Issued &rarr; Accepted &rarr; Paid in GNOT &rarr; Voided / Disputed), native **Adena Wallet** integration, dynamic cryptographic PDF audit certificate generation with embedded verification QR codes, and an interactive GnoScan Markdown portal.

---

## 🌟 Key Innovations & Value Proposition

- 🛡️ **Privacy-Preserving Client Hashing (Zero-Document Disclosure):** Document contents and customer personally identifiable information (PII) **never leave the user's browser unhashed**. The 64-character SHA-256 fingerprint is calculated entirely client-side using the browser-native W3C Web Crypto API. Raw file inputs are scrubbed prior to submission, guaranteeing that zero confidential invoice bytes reach the server or the blockchain.
- 🤝 **Bilateral Agreement Lifecycle on Gno.land:** Extends basic proof-of-existence into a stateful commercial protocol:
  - `IssueInvoice`: Contractor / issuer anchors invoice digest and commits commercial settlement terms (recipient address, GNOT amount, due date).
  - `AcceptInvoice`: Client / recipient cryptographically binds their wallet to the agreement terms on-chain.
  - `PayInvoice`: Client settles the invoice on-chain with native GNOT coins transferred directly to the issuer.
  - `VoidInvoice` / `DisputeInvoice`: Non-repudiation and conflict handling enforced directly in Gno smart contract logic.
- 🌳 **Dual-Key AVL Tree Indexing:** State is indexed across multiple deterministic AVL trees (`avl.Tree`), allowing instantaneous $O(\log N)$ on-chain queries by issuer (`byIssuer`), by recipient (`byRecipient`), and by document hash (`records`).
- 📄 **Dynamic Cryptographic PDF Audit Certificates:** Generates audit-grade PDF receipts embedded with a dynamic, high-density QR code linking directly to live Gno.land ABCI state queries.
- 🦊 **Native Adena Wallet Integration:** Seamless connection via `window.adena`, supporting `/vm.m_call` transaction dispatch for all lifecycle actions, plus 1-click passwordless Web3 login.
- 🔍 **Interactive GnoScan Markdown Portal:** Rich native GnoScan `Render()` routing:
  - `Render("")`: Global registry telemetry, total anchored records, and testnet consensus stats.
  - `Render("u/<address>")`: Address portfolio showing all commercial agreements issued and received.
  - `Render("verify/<hash>")`: Cryptographic verification seal with issuer, recipient, timestamp, and status.
  - `Render("stats")`: Protocol metrics and settlement volume.

---

## 🏛️ Protocol Architecture

```
                                  +--------------------------------------------------+
                                  |                 User Browser                     |
                                  |  - Client-Side SHA-256 (Web Crypto API)          |
                                  |  - Raw file binary scrubbed before submit        |
                                  |  - Adena Wallet Extension (window.adena)         |
                                  +------------------------+-------------------------+
                                                           |
                                      +--------------------+--------------------+
                                      |                                         |
                            (1) Sign Tx (/vm.m_call)                   (2) HTTP REST / HTML
                            [Issue / Accept / Pay / Void]                       |
                                      |                                         v
                                      v                            +--------------------------+
                         +--------------------------+              |   Django 6.1 Backend     |
                         |      Gno.land Node       |              |  - Off-Chain User Vault  |
                         |   (onyx-1 / CometBFT)    | <----------+ |  - Live Network Monitor  |
                         +--------------------------+  ABCI Query  |  - PDF Certificate + QR  |
                         | Realm:                   | (vm/qrender) |  - Dual-Tab Dashboard    |
                         | gno.land/r/.../vault     |              +--------------------------+
                         |  - avl.Tree `records`    |                           |
                         |  - avl.Tree `byIssuer`   |                           v
                         |  - avl.Tree `byRecipient`|              +--------------------------+
                         |  - GNOT Native Settlement|              |  Encrypted SQLite / DB   |
                         |  - GnoScan Markdown      |              +--------------------------+
                         +--------------------------+
```

---

## ⛓️ On-Chain Deployment Details (Onyx-1 Testnet)

| Parameter | Value |
| :--- | :--- |
| **Network** | Gno.land Onyx Testnet (`onyx-1`) |
| **Deployed Realm Path** | `gno.land/r/g12uesl2nr27jh8q63x06lrpwarrndwsngm2u3d6/v3/vault` |
| **GnoWeb Portal** | [`https://onyx.testnets.gno.land/r/.../v3/vault`](https://onyx.testnets.gno.land/r/g12uesl2nr27jh8q63x06lrpwarrndwsngm2u3d6/v3/vault) |
| **Deployment Tx Hash** | `03704970B9D2EE603B87ADF16E79B086B2BF71BC3C12710027B21036C1D00CD0` |
| **Committed Block Height** | `1501221` |
| **Deployer Key Address** | `g12uesl2nr27jh8q63x06lrpwarrndwsngm2u3d6` |
| **User Adena Wallet** | `g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2` (Funded with 30 GNOT) |
| **Explorer** | [GnoScan Explorer](https://gnoscan.io) |

---

## 📜 Gno Realm Interface (`vault.gno`)

The smart contract deployed to `gno.land/r/g12uesl2nr27jh8q63x06lrpwarrndwsngm2u3d6/v3/vault` exposes:

```go
// Register a document fingerprint with timestamp and caller address
func RegisterInvoice(fingerprint string, documentName string) string

// Issue a formal bilateral agreement with recipient address, amount, and due date
func IssueInvoice(fingerprint string, documentName string, recipient string, amountUgnot int64, dueDateUnix int64) string

// Accept agreement terms (recipient caller only)
func AcceptInvoice(fingerprint string) string

// Pay and settle an accepted invoice via native GNOT transfer
func PayInvoice(fingerprint string) string

// Void an unaccepted invoice (issuer only)
func VoidInvoice(fingerprint string) string

// Dispute an invoice (parties only)
func DisputeInvoice(fingerprint string, reason string) string

// Public query functions
func GetInvoice(fingerprint string) string
func GetUserInvoices(address string) string
func Render(path string) string
```

---

## 🚀 Quickstart & Installation

### Prerequisites
- Python 3.12+ (or 3.14)
- Go 1.22+
- Gno toolchain (`gno`, `gnokey`) v1.8.0

### 1. One-Line Setup
```bash
make setup
```
*Creates the Python virtual environment, installs pinned dependencies, and runs initial database migrations.*

### 2. Start Development Server
```bash
make run
```
*Accessible at `http://127.0.0.1:8000` (or `http://localhost:8000`).*
- **Default Test User:** `demo` / `hackathon123` (or sign in instantly with Adena wallet).

### 3. Run Test Suites
```bash
make test
```
*Executes all test suites across the stack:*
1. **Go Realm Unit Tests:** `go test ./realm/...`
2. **Gno.land Native Tests:** `gno test .` in `realm/`
3. **Django Integration & Security Tests:** `manage.py test` (22 comprehensive tests verifying PDF certificate generation, lifecycle transitions, Adena login, OWASP protections, and ABCI query integration).

### 4. Code Compliance & Linting
```bash
make lint
make format
```
*Verifies compliance against Ruff standards and Go formatting rules.*

---

## ☁️ Deployment on Render

**Live Demo:** [https://invoice-fingerprint-vault.onrender.com/](https://invoice-fingerprint-vault.onrender.com/)

This project is pre-configured for seamless 1-click deployment on [Render](https://render.com).

### Option A: Automatic via Blueprint (`render.yaml`)
1. Push your repository to GitHub.
2. In the Render Dashboard, click **New +** > **Blueprint**.
3. Select your repository. Render will automatically parse [`render.yaml`](render.yaml), configure environment variables, run [`render-build.sh`](render-build.sh) (which compiles WhiteNoise static assets and applies database migrations), and launch Gunicorn.

### Option B: Manual Web Service Setup on Render
- **Environment:** `Python`
- **Build Command:** `./render-build.sh`
- **Start Command:** `gunicorn vault_project.wsgi:application`
- **Key Environment Variables:**
  - `DEBUG`: `False`
  - `PYTHON_VERSION`: `3.12.8`
  - `DJANGO_SECRET_KEY`: *(Generate strong secret)*
  - `ALLOWED_HOSTS`: `.onrender.com,localhost,127.0.0.1`
  - `CSRF_TRUSTED_ORIGINS`: `https://*.onrender.com`
  - `GNO_RPC_URL`: `https://rpc.onyx.testnets.gno.land:443`
  - `GNO_CHAIN_ID`: `onyx-1`
  - `GNO_REALM_PATH`: `gno.land/r/g12uesl2nr27jh8q63x06lrpwarrndwsngm2u3d6/v3/vault`
  - `GNOSCAN_BASE_URL`: `https://gnoscan.io`

*Note: WhiteNoise serves all compressed CSS, JS, and invoice assets natively without requiring an external S3 bucket or CDN.*

---

## 🔒 Security & Developer Compliance

- **OWASP Compliance:** Full protection against XSS (automatic HTML escaping), CSRF protection, and SQL injection prevention via Django ORM parameterized queries.
- **Strict Input Validation:** 
  - Fingerprint inputs are enforced via regular expressions (`^[a-fA-F0-9]{64}$`).
  - Wallet addresses are verified against Cosmos/Gno bech32 formats (`^g1[a-z0-9]{36,58}$`).
- **File Upload & Privacy Guardrails:**
  - Hard limit of 10MB per document (`FILE_UPLOAD_MAX_MEMORY_SIZE = 10MB`).
  - Strict extension whitelisting (`.pdf`, `.png`, `.jpg`, `.jpeg`, `.txt`). Arbitrary script execution (.exe, .sh, .py) is blocked at the form and API boundary.
  - Raw document binary bytes are wiped from DOM file inputs prior to submission, guaranteeing client-side privacy.
- **Zero Deployment Warnings:** Evaluated against `python manage.py check --deploy` with 0 security warnings in production mode.
- **No Committed Secrets:** Private keys, SQLite runtime databases, and mnemonic seed phrases are excluded via `.gitignore`.

---

## 🧪 Sample Invoices & Test Assets

Realistic sample invoices with pre-computed hashes and companion PNG preview assets are provided in [`sample_invoices/`](sample_invoices/):

- [`invoice_apex_design_101.pdf`](sample_invoices/invoice_apex_design_101.pdf): Consulting & Smart Contract Architecture Invoice ($11,961.63)
- [`receipt_nexus_cloud_202.pdf`](sample_invoices/receipt_nexus_cloud_202.pdf): Dedicated RPC & Infrastructure Receipt ($475.00)
- [`contract_retainer_zenith_303.pdf`](sample_invoices/contract_retainer_zenith_303.pdf): Web3 Protocol Retainer & Audit Agreement (20,678.40 CHF)

Generate or refresh sample assets at any time with:
```bash
make invoices
```

---

## 🔔 Notifications & Future Work

### Implemented Today
- **In-App Wallet Inbox Badge & Toast:** Connecting an Adena wallet automatically checks `pending_received_count` and `pending_payment_count` for that `g1...` address, lighting up the navbar **Pending** pill and surfacing a toast notification linking straight to **Received Invoices**.
- **1-Click Client Notification (`mailto:` & Review Link):** Every on-chain `ISSUED` invoice includes a **Notify Client** modal allowing the issuer to open their own email client pre-filled with the sign-in, verification, and fingerprint details (zero third-party email API needed) or copy the direct review link.
- **Decentralized On-Chain Hydration:** `/dashboard/` queries `v2/vault:u/<address>` directly from Gno.land so issued and received agreements persist independently of the local database.

### Planned Enhancements (Future Work)
- **Automated Event Indexer & SMTP Alerts:** Subscribe to `chain.Emit` events (`InvoiceIssued`, `InvoiceAccepted`, `InvoicePaid`) on `onyx-1` to dispatch automated email alerts via Django's built-in `send_mail` SMTP support.
- **Gasless / Sponsored Acceptance:** Use fee-grant / sponsored transactions so non-crypto clients can click **Accept Terms** with 0 GNOT in their wallet.

---

## 📄 License

MIT License. Built with pride for the **Gnome Tavern (Gno.land Hackathon 2026)**.
