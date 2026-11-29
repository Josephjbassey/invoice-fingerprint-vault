/**
 * Adena Wallet Integration & Resilient Client for Gno.land
 */
window.VaultWallet = {
    account: null,
    chainId: 'onyx-1',

    isInstalled() {
        return typeof window.adena !== 'undefined';
    },

    async connect(skipSessionSync = false) {
        if (!this.isInstalled()) {
            throw new Error("Adena wallet extension not detected. Please install Adena from https://adena.app");
        }

        try {
            // Establish connection with wallet
            if (typeof window.adena.AddEstablish === 'function') {
                await window.adena.AddEstablish("Invoice Fingerprint Vault");
            } else if (typeof window.adena.AddEstablishConnection === 'function') {
                await window.adena.AddEstablishConnection("Invoice Fingerprint Vault");
            }

            // Retrieve account information
            const accountRes = await window.adena.GetAccount();
            if (accountRes && (accountRes.data || accountRes.status === 'success')) {
                const addr = (accountRes.data && accountRes.data.address) || accountRes.address;
                if (addr) {
                    this.account = addr;
                    this.updateUI();
                    if (!skipSessionSync) {
                        this.syncWalletSession(addr);
                    }
                    return this.account;
                }
            }
            throw new Error((accountRes && accountRes.message) || "Failed to retrieve account from Adena");
        } catch (err) {
            console.error("Adena connection error:", err);
            throw err;
        }
    },

    getCsrfToken() {
        const meta = document.querySelector('meta[name="csrf-token"]');
        if (meta && meta.content) return meta.content;
        const input = document.querySelector('[name=csrfmiddlewaretoken]');
        if (input && input.value) return input.value;
        const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : '';
    },

    async syncWalletSession(addr, showNotifToast = true) {
        if (!addr) return;
        try {
            const res = await fetch('/api/wallet-connect/', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this.getCsrfToken(),
                },
                body: JSON.stringify({ address: addr })
            });
            const data = await res.json();
            if (data && data.success) {
                const totalPending = (data.pending_received_count || 0) + (data.pending_payment_count || 0);
                const badge = document.getElementById('wallet-notif-badge');
                const countEl = document.getElementById('wallet-notif-count');
                if (badge && countEl) {
                    if (totalPending > 0) {
                        countEl.innerText = totalPending;
                        badge.classList.remove('hidden');
                        badge.classList.add('inline-flex');
                        if (showNotifToast && typeof window.showToast === 'function') {
                            const shortAddr = `${addr.slice(0, 8)}...${addr.slice(-4)}`;
                            window.showToast(`${totalPending} pending invoice(s) for wallet ${shortAddr}`);
                        }
                    } else {
                        badge.classList.add('hidden');
                        badge.classList.remove('inline-flex');
                    }
                }
            }
            return data;
        } catch (e) {
            console.debug("Wallet session sync:", e);
        }
    },

    updateUI() {
        const addrEls = document.querySelectorAll('.wallet-address-display');
        const connectBtns = document.querySelectorAll('.wallet-connect-btn');
        const hiddenInputs = document.querySelectorAll('input[name="submitter_address"]');

        if (this.account) {
            const shortAddr = `${this.account.slice(0, 6)}...${this.account.slice(-4)}`;
            addrEls.forEach(el => {
                el.innerText = shortAddr;
                el.classList.remove('hidden');
            });
            connectBtns.forEach(btn => {
                btn.innerHTML = `
                    <span class="inline-block w-2 h-2 rounded-full bg-emerald-400 mr-2"></span>
                    <span>${shortAddr}</span>
                `;
                btn.classList.remove('bg-amber-600', 'hover:bg-amber-500');
                btn.classList.add('bg-zinc-800', 'border', 'border-emerald-500/40', 'text-emerald-400');
            });
            hiddenInputs.forEach(input => {
                input.value = this.account;
            });
        }
    },

    async signInWithWallet() {
        // Skip background syncWalletSession() here so it does not race /api/wallet-nonce/ on a new session cookie
        const addr = await this.connect(true);
        if (!addr) throw new Error("No address returned from Adena");

        const nonceRes = await fetch('/api/wallet-nonce/', { credentials: 'same-origin' });
        const nonceData = await nonceRes.json();
        const nonce = nonceData.nonce;
        if (!nonce) throw new Error("Failed to obtain login nonce");

        const authMsg = `Invoice Fingerprint Vault Sign-In\nDomain: ${nonceData.domain || window.location.host}\nNonce: ${nonce}`;
        const signDoc = {
            chain_id: "",
            account_number: "0",
            sequence: "0",
            fee: { amount: [], gas: "0" },
            msgs: [{
                type: "sign/MsgSignData",
                value: {
                    signer: addr,
                    data: btoa(authMsg),
                }
            }],
            memo: nonce,
        };

        let signRes = null;
        if (typeof window.adena.SignArbitrary === 'function') {
            signRes = await window.adena.SignArbitrary({
                signer: addr,
                data: authMsg,
            });
        } else if (typeof window.adena.SignTx === 'function') {
            signRes = await window.adena.SignTx({
                messages: [{
                    type: "/vm.m_call",
                    value: {
                        caller: addr,
                        pkg_path: "gno.land/r/g12uesl2nr27jh8q63x06lrpwarrndwsngm2u3d6/v3/vault",
                        func: "HasRecord",
                        send: "",
                        args: ["0".repeat(64)],
                    }
                }],
                gasFee: 1000000,
                gasWanted: 1000000,
                memo: nonce,
            });
        } else {
            throw new Error("Adena wallet signing API (SignArbitrary/SignTx) not available");
        }

        if (!signRes || signRes.status === 'failure' || (typeof signRes.code === 'number' && signRes.code !== 0)) {
            throw new Error((signRes && signRes.message) || "Wallet sign-in signature rejected");
        }

        const sigObj = (signRes.data && signRes.data.signature) || signRes.signature || {};
        const pubKey =
            (sigObj.pubKey && sigObj.pubKey.value) ||
            (sigObj.pub_key && sigObj.pub_key.value) ||
            (signRes.data && signRes.data.pubKey) ||
            "";
        const signature =
            (typeof sigObj === 'string' ? sigObj : sigObj.signature) ||
            (signRes.data && signRes.data.signatureValue) ||
            "";
        const signedDoc = (signRes.data && signRes.data.signed) || signDoc;

        const nextParam = new URLSearchParams(window.location.search).get('next');
        const response = await fetch('/api/wallet-login/', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': this.getCsrfToken(),
            },
            body: JSON.stringify({
                address: addr,
                nonce: nonce,
                pub_key: pubKey,
                signature: signature,
                sign_doc: signedDoc,
                next: nextParam || '/dashboard/',
            })
        });
        const data = await response.json();
        if (data.success) {
            window.location.href = data.redirect || '/dashboard/';
        } else {
            throw new Error(data.error || "Wallet authentication failed");
        }
    },

    _parseTxResult(txRes, fallbackError) {
        if (!txRes) {
            throw new Error(fallbackError || "No response from Adena wallet");
        }
        // Reject explicit Adena cancellation / failure payloads even if data is non-null
        if (
            txRes.status === 'failure' ||
            txRes.status === 'error' ||
            txRes.type === 'TRANSACTION_REJECTED' ||
            (typeof txRes.code === 'number' && txRes.code !== 0)
        ) {
            throw new Error(txRes.message || txRes.type || fallbackError || "Transaction rejected by user");
        }
        if (txRes.status !== 'success' && txRes.code !== 0) {
            throw new Error(txRes.message || fallbackError || "Transaction was not approved");
        }
        const txHash = (txRes.data && (txRes.data.hash || txRes.data.txhash)) || txRes.hash || '';
        if (!txHash) {
            throw new Error(fallbackError || "Transaction cancelled or no transaction hash returned");
        }
        return {
            success: true,
            txHash: txHash,
            raw: txRes
        };
    },

    async signAndSubmitFingerprint(fingerprint, docName, realmPath, recipient = '', amountGnot = 0, dueDate = 0) {
        if (!this.isInstalled()) {
            throw new Error("Adena wallet not detected");
        }
        if (!this.account) {
            await this.connect();
        }

        const amountUgnot = Math.round(Number(amountGnot || 0) * 1000000);
        let funcName = "RegisterInvoice";
        let funcArgs = [fingerprint, docName];

        if (recipient || amountUgnot > 0 || dueDate > 0) {
            funcName = "IssueInvoice";
            funcArgs = [fingerprint, docName, recipient, String(amountUgnot), String(dueDate)];
        }

        const message = {
            type: "/vm.m_call",
            value: {
                caller: this.account,
                pkg_path: realmPath,
                func: funcName,
                send: "",
                args: funcArgs,
            }
        };

        try {
            const txRes = await window.adena.DoContract({
                messages: [message],
                gasFee: 1000000,
                gasWanted: 10000000,
                memo: "Invoice anchoring on Gno.land protocol",
            });
            return this._parseTxResult(txRes, "Transaction rejected or simulation failed");
        } catch (err) {
            console.error("Adena transaction error:", err);
            throw err;
        }
    },

    async acceptInvoice(fingerprint, realmPath) {
        if (!this.account) await this.connect();
        const message = {
            type: "/vm.m_call",
            value: {
                caller: this.account,
                pkg_path: realmPath,
                func: "AcceptInvoice",
                send: "",
                args: [fingerprint],
            }
        };
        const txRes = await window.adena.DoContract({
            messages: [message],
            gasFee: 1000000,
            gasWanted: 10000000,
            memo: "Accept invoice agreement on Gno.land",
        });
        return this._parseTxResult(txRes, "Accept transaction rejected");
    },

    async payInvoice(fingerprint, amountUgnot, realmPath) {
        if (!this.account) await this.connect();
        const sendCoins = amountUgnot > 0 ? `${amountUgnot}ugnot` : "";
        const message = {
            type: "/vm.m_call",
            value: {
                caller: this.account,
                pkg_path: realmPath,
                func: "PayInvoice",
                send: sendCoins,
                args: [fingerprint],
            }
        };
        const txRes = await window.adena.DoContract({
            messages: [message],
            gasFee: 1000000,
            gasWanted: 10000000,
            memo: `Settling invoice payment on Gno.land (${sendCoins})`,
        });
        return this._parseTxResult(txRes, "Payment transaction rejected");
    },

    async voidInvoice(fingerprint, reasonOrRealmPath, maybeRealmPath) {
        if (!this.account) await this.connect();
        const realmPath = maybeRealmPath || reasonOrRealmPath;
        const reason = maybeRealmPath ? (reasonOrRealmPath || "cancelled by issuer") : "cancelled by issuer";
        const message = {
            type: "/vm.m_call",
            value: {
                caller: this.account,
                pkg_path: realmPath,
                func: "VoidInvoice",
                send: "",
                args: [fingerprint, reason],
            }
        };
        const txRes = await window.adena.DoContract({
            messages: [message],
            gasFee: 1000000,
            gasWanted: 10000000,
            memo: "Voiding invoice on Gno.land",
        });
        return this._parseTxResult(txRes, "Void transaction rejected");
    }
};

// Quietly restore connected Adena wallet state across page navigations
document.addEventListener('DOMContentLoaded', () => {
    if (window.VaultWallet && window.VaultWallet.isInstalled()) {
        window.adena.GetAccount().then(res => {
            const addr = (res && res.data && res.data.address) || (res && res.address);
            if (addr && addr.startsWith('g1')) {
                window.VaultWallet.account = addr;
                window.VaultWallet.updateUI();
                window.VaultWallet.syncWalletSession(addr, false);
            }
        }).catch(() => {});
    }
});

// Auto-check on page load
document.addEventListener('DOMContentLoaded', () => {
    if (window.VaultWallet.isInstalled()) {
        window.adena.GetAccount().then(res => {
            const addr = (res && res.data && res.data.address) || (res && res.address);
            if (addr) {
                window.VaultWallet.account = addr;
                window.VaultWallet.updateUI();
                window.VaultWallet.syncWalletSession(addr);
            }
        }).catch(() => {});
    }
});
