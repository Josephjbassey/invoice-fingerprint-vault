"""
Invoice Fingerprint Vault — Comprehensive Test Suite
Validates authentication, access controls, input sanitization, file limits,
proof-of-existence queries, and on-chain RPC integration.
"""

import base64
import hashlib
import json
from unittest.mock import patch

import ecdsa
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from .crypto_auth import pubkey_to_gno_address
from .models import InvoiceVaultEntry


def _make_signed_wallet_payload(client: Client, sk: ecdsa.SigningKey | None = None):
    if sk is None:
        sk = ecdsa.SigningKey.generate(curve=ecdsa.SECP256k1)
    vk = sk.get_verifying_key()
    pub_bytes = vk.to_string("compressed")
    addr = pubkey_to_gno_address(pub_bytes)
    nonce = client.get(reverse("api_wallet_nonce")).json()["nonce"]
    sign_doc = {"memo": nonce, "msgs": [{"type": "sign/MsgSignData", "value": {"signer": addr}}]}
    canonical = json.dumps(sign_doc, separators=(",", ":"), sort_keys=True).encode("utf-8")
    digest = hashlib.sha256(canonical).digest()
    sig_bytes = sk.sign_digest(digest, sigencode=ecdsa.util.sigencode_string)
    return addr, {
        "address": addr,
        "nonce": nonce,
        "pub_key": base64.b64encode(pub_bytes).decode("utf-8"),
        "signature": base64.b64encode(sig_bytes).decode("utf-8"),
        "sign_doc": sign_doc,
    }


class InvoiceVaultSecurityAndIntegrationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="testauditor", password="SecurePassword123!")
        self.client = Client()
        self.client.login(username="testauditor", password="SecurePassword123!")

    # -------------------------------------------------------------
    # 1. Document Upload & File Validation Tests
    # -------------------------------------------------------------
    def test_upload_valid_invoice(self):
        content = b"INVOICE #INV-2026-999\nClient: Global Tech\nTotal: $12,500.00"
        expected_hash = hashlib.sha256(content).hexdigest()
        uploaded = SimpleUploadedFile("invoice_999.pdf", content, content_type="application/pdf")

        response = self.client.post(
            reverse("upload"),
            {
                "document": uploaded,
                "submitter_address": "g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2",
                "tx_hash": "8891AF70E1FAE545BA99C37DCE627E0357B94415C2BC3B7CA349ADAFF4F487D3",
            },
        )
        self.assertEqual(response.status_code, 200)

        entry = InvoiceVaultEntry.objects.get(fingerprint=expected_hash)
        self.assertEqual(entry.document_name, "invoice_999.pdf")
        self.assertEqual(entry.submitter_address, "g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2")
        self.assertIn(expected_hash, response.content.decode("utf-8"))

    def test_upload_precomputed_fingerprint_without_file(self):
        """Allows anchoring pre-computed SHA-256 fingerprint without re-uploading file."""
        fp = "c" * 64
        response = self.client.post(
            reverse("upload"),
            {
                "fingerprint": fp,
                "document_name": "prehashed_invoice.pdf",
                "submitter_address": "g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2",
                "tx_hash": "tx-precomputed-123",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(InvoiceVaultEntry.objects.filter(fingerprint=fp).exists())
        entry = InvoiceVaultEntry.objects.get(fingerprint=fp)
        self.assertEqual(entry.document_name, "prehashed_invoice.pdf")

    def test_upload_disallowed_file_extension(self):
        """Ensures non-document files (.exe, .sh) are rejected."""
        malicious_content = b"#!/bin/bash\necho hack"
        uploaded = SimpleUploadedFile("script.sh", malicious_content, content_type="application/x-sh")

        response = self.client.post(
            reverse("upload"),
            {
                "document": uploaded,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(InvoiceVaultEntry.objects.filter(document_name="script.sh").exists())

    def test_upload_file_size_exceeds_limit(self):
        """Rejects files larger than 10MB."""
        oversized = SimpleUploadedFile("large_invoice.pdf", b"x" * (11 * 1024 * 1024), content_type="application/pdf")
        response = self.client.post(reverse("upload"), {"document": oversized})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(InvoiceVaultEntry.objects.filter(document_name="large_invoice.pdf").exists())

    # -------------------------------------------------------------
    # 2. Access Control & Authentication Gating
    # -------------------------------------------------------------
    def test_unauthenticated_access_redirects(self):
        anon_client = Client()
        # Upload route requires authentication
        resp_upload = anon_client.get(reverse("upload"))
        self.assertEqual(resp_upload.status_code, 302)
        self.assertIn(reverse("login"), resp_upload.url)

        # Dashboard requires authentication
        resp_dash = anon_client.get(reverse("dashboard"))
        self.assertEqual(resp_dash.status_code, 302)
        self.assertIn(reverse("login"), resp_dash.url)

        # Public verification is accessible to anyone
        resp_verify = anon_client.get(reverse("verify"))
        self.assertEqual(resp_verify.status_code, 200)

    # -------------------------------------------------------------
    # 3. Public Verification Portal
    # -------------------------------------------------------------
    @patch("django_app.views.verify_fingerprint_onchain")
    def test_verify_by_hash_query(self, mock_verify):
        mock_verify.return_value = {
            "verified": True,
            "source": "Gno.land Testnet (onyx-1)",
            "details": "VALID ON-CHAIN",
        }
        test_hash = "53ed60e76da28e574e533a9dd80a8dc13012aafaee8652e488c0bb5287b54d4c"
        InvoiceVaultEntry.objects.create(
            user=self.user,
            document_name="apex_design.pdf",
            fingerprint=test_hash,
            submitter_address="g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2",
            tx_hash="8891AF70E1FAE545BA99C37DCE627E0357B94415C2BC3B7CA349ADAFF4F487D3",
        )

        response = self.client.get(reverse("verify") + f"?hash={test_hash}")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, test_hash)
        self.assertContains(response, "apex_design.pdf")
        self.assertContains(response, "VERIFIED PROOF OF EXISTENCE")

    def test_verify_invalid_hash_format(self):
        """Ensures malformed or non-hex hashes display a friendly validation error."""
        response = self.client.get(reverse("verify") + "?hash=not-a-valid-sha256")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Invalid SHA-256 fingerprint format")

    def test_verify_by_file_upload(self):
        content = b"TEST RECEIPT #4411"
        computed_hash = hashlib.sha256(content).hexdigest()
        uploaded = SimpleUploadedFile("receipt.pdf", content, content_type="application/pdf")

        response = self.client.post(
            reverse("verify"),
            {
                "document": uploaded,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, computed_hash)

    # -------------------------------------------------------------
    # 4. Adena Wallet API & Passwordless Login
    # -------------------------------------------------------------
    def test_wallet_login_success(self):
        anon_client = Client()
        valid_gno_addr, payload = _make_signed_wallet_payload(anon_client)
        response = anon_client.post(reverse("api_wallet_login"), data=payload, content_type="application/json")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("redirect"), "/dashboard/")
        self.assertTrue(User.objects.filter(username=valid_gno_addr).exists())

    def test_wallet_login_adena_sign_arbitrary_adr036(self):
        """Verifies Adena SignArbitrary ADR-036 signDoc where nonce is base64-encoded inside msgs[0].value.data."""
        import base64
        import hashlib

        import ecdsa
        from ecdsa.util import sigencode_string

        from django_app.crypto_auth import pubkey_to_gno_address

        anon_client = Client()
        sk = ecdsa.SigningKey.generate(curve=ecdsa.SECP256k1)
        pub_compressed = sk.verifying_key.to_string("compressed")
        addr = pubkey_to_gno_address(pub_compressed)
        nonce = anon_client.get(reverse("api_wallet_nonce")).json()["nonce"]
        auth_msg = f"Invoice Fingerprint Vault Sign-In\nDomain: testserver\nNonce: {nonce}"
        sign_doc = {
            "chain_id": "onyx-1",
            "account_number": "0",
            "sequence": "0",
            "fee": {"amount": [], "gas": "0"},
            "msgs": [{"type": "sign/MsgSignData", "value": {"signer": addr, "data": base64.b64encode(auth_msg.encode()).decode()}}],
            "memo": "",
        }
        canonical = json.dumps(sign_doc, separators=(",", ":"), sort_keys=True).encode("utf-8")
        sig = sk.sign_deterministic(canonical, hashfunc=hashlib.sha256, sigencode=sigencode_string)
        resp = anon_client.post(
            reverse("api_wallet_login"),
            data={
                "address": addr,
                "nonce": nonce,
                "pub_key": base64.b64encode(pub_compressed).decode(),
                "signature": base64.b64encode(sig).decode(),
                "sign_doc": sign_doc,
            },
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json().get("success"))

    def test_wallet_login_rejects_unsigned_request(self):
        """Rejects wallet login attempts without a valid signed nonce."""
        anon_client = Client()
        resp = anon_client.post(
            reverse("api_wallet_login"),
            data={"address": "g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2"},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 401)

    def test_wallet_login_invalid_address(self):
        anon_client = Client()
        # Invalid prefix
        resp = anon_client.post(
            reverse("api_wallet_login"),
            data={"address": "0x71C63F56434419A65F3480D61D2B9D6F7C85"},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

        # Too short
        resp2 = anon_client.post(
            reverse("api_wallet_login"), data={"address": "g1short"}, content_type="application/json"
        )
        self.assertEqual(resp2.status_code, 400)

    # -------------------------------------------------------------
    # 5. Cryptographic Proof Receipt Download
    # -------------------------------------------------------------
    def test_certificate_download_schema(self):
        test_hash = "e" * 64
        entry = InvoiceVaultEntry.objects.create(
            user=self.user,
            document_name="cloud_infrastructure.pdf",
            fingerprint=test_hash,
            submitter_address="g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2",
            tx_hash="8891AF70E1FAE545BA99C37DCE627E0357B94415C2BC3B7CA349ADAFF4F487D3",
        )
        response = self.client.get(reverse("certificate_download", args=[entry.id]))
        self.assertEqual(response.status_code, 200)
        self.assertIn("application/json", response["Content-Type"])
        self.assertIn(f"proof-{test_hash[:12]}.json", response["Content-Disposition"])

        payload = json.loads(response.content.decode("utf-8"))
        self.assertEqual(payload["sha256_fingerprint"], test_hash)
        self.assertEqual(payload["document_name"], "cloud_infrastructure.pdf")
        self.assertEqual(payload["status"], "VALID_ON_CHAIN")

    # -------------------------------------------------------------
    # 6. AJAX Hash & Entry Recording APIs
    # -------------------------------------------------------------
    def test_api_compute_hash(self):
        sample_data = b"SAMPLE TEST INVOICE CONTENT"
        expected = hashlib.sha256(sample_data).hexdigest()
        uploaded = SimpleUploadedFile("sample.txt", sample_data, content_type="text/plain")

        response = self.client.post(reverse("api_compute_hash"), {"document": uploaded})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data.get("fingerprint"), expected)

    def test_api_record_entry_validation(self):
        # Valid entry
        valid_data = {
            "fingerprint": "b" * 64,
            "document_name": "audit_contract.pdf",
            "submitter_address": "g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2",
            "tx_hash": "tx-123",
        }
        resp = self.client.post(reverse("api_record_entry"), data=valid_data, content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(InvoiceVaultEntry.objects.filter(fingerprint="b" * 64).exists())

        # Invalid fingerprint format
        invalid_data = {
            "fingerprint": "invalid-hash",
            "document_name": "bad.pdf",
        }
        resp_err = self.client.post(reverse("api_record_entry"), data=invalid_data, content_type="application/json")
        self.assertEqual(resp_err.status_code, 400)

    # -------------------------------------------------------------
    # 7. Persistence & Dashboard Visibility Lifecycle Tests
    # -------------------------------------------------------------
    def test_dashboard_visibility_after_logout_and_relogin(self):
        """
        Validates the critical bugfix:
        1. User creates entry via wallet address
        2. Logs out
        3. Logs back in with Adena wallet login OR password login
        4. Entry persists and is visible on dashboard
        """
        sk = ecdsa.SigningKey.generate(curve=ecdsa.SECP256k1)
        adena_addr = pubkey_to_gno_address(sk.get_verifying_key().to_string("compressed"))
        test_hash = "d" * 64
        InvoiceVaultEntry.objects.create(
            user=self.user,
            document_name="critical_tax_audit.pdf",
            fingerprint=test_hash,
            submitter_address=adena_addr,
            tx_hash="tx-verified-onchain-999",
        )

        # Confirm visible while logged in as username
        resp1 = self.client.get(reverse("dashboard"))
        self.assertEqual(resp1.status_code, 200)
        self.assertContains(resp1, "critical_tax_audit.pdf")

        # 1. Log out
        self.client.logout()

        # 2. Log in using signed Adena wallet nonce
        _, payload = _make_signed_wallet_payload(self.client, sk)
        resp_login = self.client.post(
            reverse("api_wallet_login"),
            data=payload,
            content_type="application/json",
        )
        self.assertEqual(resp_login.status_code, 200)

        # 3. Check dashboard again: must display the entry!
        resp2 = self.client.get(reverse("dashboard"))
        self.assertEqual(resp2.status_code, 200)
        self.assertContains(resp2, "critical_tax_audit.pdf")
        self.assertContains(resp2, test_hash[:10])

        # 4. Log out again, log back in as original username user
        self.client.logout()
        self.client.login(username="testauditor", password="SecurePassword123!")

        resp3 = self.client.get(reverse("dashboard") + f"?wallet={adena_addr}")
        self.assertEqual(resp3.status_code, 200)
        self.assertContains(resp3, "critical_tax_audit.pdf")

    def test_api_wallet_connect_linking(self):
        """Validates that connecting a wallet associates orphaned entries."""
        wallet = "g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2"
        other_user = User.objects.create_user(username="otheruser", password="password")
        entry = InvoiceVaultEntry.objects.create(
            user=other_user,
            document_name="linked_receipt.pdf",
            fingerprint="f" * 64,
            submitter_address=wallet,
        )

        resp = self.client.post(
            reverse("api_wallet_connect"),
            data={"address": wallet},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        entry.refresh_from_db()
        self.assertEqual(entry.user, self.user)

    def test_api_wallet_connect_notifications(self):
        """Validates that connecting a wallet returns pending invoice notifications for that address."""
        bob_wallet = "g1bob00000000000000000000000000000000000"
        alice_wallet = "g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2"
        InvoiceVaultEntry.objects.create(
            user=self.user,
            document_name="pending_for_bob.pdf",
            fingerprint="7" * 64,
            submitter_address=alice_wallet,
            recipient_address=bob_wallet,
            amount_ugnot=12000000,
            status="ISSUED",
        )
        InvoiceVaultEntry.objects.create(
            user=self.user,
            document_name="payable_by_bob.pdf",
            fingerprint="8" * 64,
            submitter_address=alice_wallet,
            recipient_address=bob_wallet,
            amount_ugnot=5000000,
            status="ACCEPTED",
        )

        resp = self.client.post(
            reverse("api_wallet_connect"),
            data={"address": bob_wallet},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["pending_received_count"], 1)
        self.assertEqual(data["pending_payment_count"], 1)
        self.assertEqual(data["pending_received"][0]["document_name"], "pending_for_bob.pdf")

    @patch("django_app.views.verify_fingerprint_onchain")
    def test_api_sync_onchain_proof(self, mock_verify):
        """Tests importing an on-chain verified hash into user's vault."""
        sample_hash = "53ed60e76da28e574e533a9dd80a8dc13012aafaee8652e488c0bb5287b54d4c"
        mock_verify.return_value = {
            "verified": True,
            "source": "Gno.land Testnet (onyx-1)",
            "details": "- **Document:** invoice_apex_design_101.pdf\n- **Submitter:** `g12uesl2nr27jh8q63x06lrpwarrndwsngm2u3d6`",
        }
        resp = self.client.post(
            reverse("api_sync_onchain"),
            data={"fingerprint": sample_hash},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data.get("success"))
        self.assertTrue(InvoiceVaultEntry.objects.filter(fingerprint=sample_hash).exists())

    # -------------------------------------------------------------
    # 7. Public Content & Educational View Tests
    # -------------------------------------------------------------
    def test_landing_page_renders_with_sample_fixtures(self):
        anon_client = Client()
        response = anon_client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Send Invoices Clients")
        self.assertContains(response, "invoice_apex_design_101.pdf")
        self.assertContains(response, "receipt_nexus_cloud_202.pdf")
        self.assertContains(response, "contract_retainer_zenith_303.pdf")
        self.assertContains(response, "53ed60e76da28e574e533a9dd80a8dc13012aafaee8652e488c0bb5287b54d4c")

    def test_how_it_works_architecture_page(self):
        anon_client = Client()
        response = anon_client.get(reverse("how_it_works"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Security Architecture")
        self.assertContains(response, "SHA-256")
        self.assertContains(response, "gno.land/p/demo/avl")

    def test_privacy_and_terms_pages(self):
        anon_client = Client()
        resp_priv = anon_client.get(reverse("privacy"))
        self.assertEqual(resp_priv.status_code, 200)
        self.assertContains(resp_priv, "Privacy-Preserving")

        resp_terms = anon_client.get(reverse("terms"))
        self.assertEqual(resp_terms.status_code, 200)
        self.assertContains(resp_terms, "Proof-of-Existence Disclaimers")

    # -------------------------------------------------------------
    # 8. Dynamic QR PDF Certificate & Bilateral Lifecycle Tests
    # -------------------------------------------------------------
    def test_certificate_pdf_generation(self):
        """Validates dynamic PDF audit certificate generation with embedded QR code."""
        test_hash = "a" * 64
        entry = InvoiceVaultEntry.objects.create(
            user=self.user,
            document_name="official_enterprise_invoice.pdf",
            fingerprint=test_hash,
            submitter_address="g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2",
            recipient_address="g1w57zk2ryq6ldrlwtsvp0mhs5r8g7qflp2upe4l",
            amount_ugnot=25000000,
            status="ACCEPTED",
            tx_hash="8891AF70E1FAE545BA99C37DCE627E0357B94415C2BC3B7CA349ADAFF4F487D3",
        )
        response = self.client.get(reverse("certificate_pdf", args=[entry.id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn(f"proof-certificate-{test_hash[:12]}.pdf", response["Content-Disposition"])
        # Verify PDF magic header
        self.assertTrue(response.content.startswith(b"%PDF-"))
        self.assertGreater(len(response.content), 1000)

    @patch("django_app.views.verify_fingerprint_onchain")
    def test_api_invoice_action_lifecycle(self, mock_verify):
        """Validates state transitions: ISSUED -> ACCEPTED -> PAID (requires auth + on-chain confirmation)."""
        test_hash = "9" * 64
        entry = InvoiceVaultEntry.objects.create(
            user=self.user,
            document_name="freelance_consulting.pdf",
            fingerprint=test_hash,
            submitter_address="g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2",
            recipient_address="g1w57zk2ryq6ldrlwtsvp0mhs5r8g7qflp2upe4l",
            amount_ugnot=10000000,
            status="ISSUED",
            tx_hash="tx-issue-000",
        )

        # Unauthenticated caller is rejected
        anon = Client()
        resp_anon = anon.post(
            reverse("api_invoice_action"),
            data={"fingerprint": test_hash, "action": "accept", "tx_hash": "tx-1"},
            content_type="application/json",
        )
        self.assertEqual(resp_anon.status_code, 302)

        # Non-party authenticated user is rejected (403)
        User.objects.create_user(username="stranger", password="Password123!")
        stranger_client = Client()
        stranger_client.login(username="stranger", password="Password123!")
        resp_stranger = stranger_client.post(
            reverse("api_invoice_action"),
            data={"fingerprint": test_hash, "action": "accept", "tx_hash": "tx-1"},
            content_type="application/json",
        )
        self.assertEqual(resp_stranger.status_code, 403)

        # 1. Action: accept (confirmed on-chain)
        mock_verify.return_value = {"verified": True, "details": "Lifecycle Status: **ACCEPTED**"}
        resp_accept = self.client.post(
            reverse("api_invoice_action"),
            data={
                "fingerprint": test_hash,
                "action": "accept",
                "tx_hash": "tx-accept-111",
            },
            content_type="application/json",
        )
        self.assertEqual(resp_accept.status_code, 200)
        entry.refresh_from_db()
        self.assertEqual(entry.status, "ACCEPTED")
        self.assertIsNotNone(entry.accepted_at)

        # 2. Action: pay (if not yet confirmed on-chain -> 409)
        mock_verify.return_value = {"verified": True, "details": "Lifecycle Status: **ACCEPTED**"}
        resp_unconfirmed = self.client.post(
            reverse("api_invoice_action"),
            data={"fingerprint": test_hash, "action": "pay", "tx_hash": "tx-pay-222"},
            content_type="application/json",
        )
        self.assertEqual(resp_unconfirmed.status_code, 409)

        # Confirmed PAID on-chain -> 200
        mock_verify.return_value = {"verified": True, "details": "Lifecycle Status: **PAID**"}
        resp_pay = self.client.post(
            reverse("api_invoice_action"),
            data={
                "fingerprint": test_hash,
                "action": "pay",
                "tx_hash": "tx-pay-222",
            },
            content_type="application/json",
        )
        self.assertEqual(resp_pay.status_code, 200)
        entry.refresh_from_db()
        self.assertEqual(entry.status, "PAID")
        self.assertIsNotNone(entry.paid_at)
        self.assertEqual(entry.paid_tx, "tx-pay-222")

    def test_dashboard_tab_filtering(self):
        """Ensures dashboard tabs separate issued vs received invoices."""
        my_wallet = "g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2"
        other_wallet = "g1other00000000000000000000000000000000"

        # Create issued invoice
        InvoiceVaultEntry.objects.create(
            user=self.user,
            document_name="issued_invoice.pdf",
            fingerprint="1" * 64,
            submitter_address=my_wallet,
            recipient_address=other_wallet,
            amount_ugnot=5000000,
            status="ISSUED",
        )

        # Create received invoice
        InvoiceVaultEntry.objects.create(
            user=self.user,
            document_name="received_invoice.pdf",
            fingerprint="2" * 64,
            submitter_address=other_wallet,
            recipient_address=my_wallet,
            amount_ugnot=8000000,
            status="ISSUED",
        )

        # All records
        resp_all = self.client.get(reverse("dashboard") + f"?wallet={my_wallet}&tab=all")
        self.assertEqual(resp_all.status_code, 200)
        self.assertContains(resp_all, "issued_invoice.pdf")
        self.assertContains(resp_all, "received_invoice.pdf")

        # Issued tab
        resp_issued = self.client.get(reverse("dashboard") + f"?wallet={my_wallet}&tab=issued")
        self.assertEqual(resp_issued.status_code, 200)
        self.assertContains(resp_issued, "issued_invoice.pdf")
        self.assertNotContains(resp_issued, "received_invoice.pdf")

        # Received tab
        resp_received = self.client.get(reverse("dashboard") + f"?wallet={my_wallet}&tab=received")
        self.assertEqual(resp_received.status_code, 200)
        self.assertContains(resp_received, "received_invoice.pdf")
        self.assertNotContains(resp_received, "issued_invoice.pdf")

    # -------------------------------------------------------------
    # 9. UX & Integrity Regression Tests (Cancelled Tx, GnoScan URL, Pre-Check, Draft Delete)
    # -------------------------------------------------------------
    def test_api_record_entry_requires_tx_hash(self):
        """Cancelled Adena signing (empty tx_hash) must not record an on-chain entry."""
        resp = self.client.post(
            reverse("api_record_entry"),
            data={
                "fingerprint": "a" * 64,
                "document_name": "cancelled.pdf",
                "submitter_address": "g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2",
                "tx_hash": "",
            },
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(InvoiceVaultEntry.objects.filter(fingerprint="a" * 64).exists())

    def test_gnoscan_link_formatting_hex_and_base64(self):
        """Ensures GnoScan URLs use /transactions/details?chainId=onyx-1&txhash=<hex>."""
        from .views import _build_gnoscan_link

        # Base64 tx hash from gnokey/Adena (block 1498465 tx)
        b64_tx = "sGIJtgIlqmmHvxEzAjhe/5Jk/L5X7uezmk+q/gsf8FM="
        link = _build_gnoscan_link(b64_tx)
        self.assertIn(
            "/transactions/details?chainId=onyx-1&txhash=b06209b60225aa6987bf113302385eff9264fcbe57eee7b39a4faafe0b1ff053",
            link,
        )
        self.assertEqual(_build_gnoscan_link(""), "")

    @patch("django_app.views.verify_fingerprint_onchain")
    def test_api_check_hash_onchain(self, mock_verify):
        """Pre-check endpoint detects fingerprints already anchored on-chain."""
        sample_hash = "53ed60e76da28e574e533a9dd80a8dc13012aafaee8652e488c0bb5287b54d4c"
        mock_verify.return_value = {"verified": True, "details": "VALID ON-CHAIN"}
        resp = self.client.get(reverse("api_check_hash") + f"?hash={sample_hash}")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json().get("exists_onchain"))

    def test_api_delete_local_draft(self):
        """Users can remove LOCAL_DRAFT entries, while on-chain entries remain protected."""
        draft = InvoiceVaultEntry.objects.create(
            user=self.user,
            document_name="draft.pdf",
            fingerprint="4" * 64,
            submitter_address="g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2",
            status="LOCAL_DRAFT",
            tx_hash="",
        )
        anchored = InvoiceVaultEntry.objects.create(
            user=self.user,
            document_name="anchored.pdf",
            fingerprint="5" * 64,
            submitter_address="g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2",
            status="ISSUED",
            tx_hash="b06209b60225aa6987bf113302385eff9264fcbe57eee7b39a4faafe0b1ff053",
        )

        resp_del = self.client.post(
            reverse("api_delete_entry"),
            data={"id": draft.id},
            content_type="application/json",
        )
        self.assertEqual(resp_del.status_code, 200)
        self.assertFalse(InvoiceVaultEntry.objects.filter(id=draft.id).exists())

        resp_prot = self.client.post(
            reverse("api_delete_entry"),
            data={"id": anchored.id},
            content_type="application/json",
        )
        self.assertEqual(resp_prot.status_code, 400)
        self.assertTrue(InvoiceVaultEntry.objects.filter(id=anchored.id).exists())

    def test_email_registration_and_onboarding_card(self):
        """Users can register with email+password and see the Adena wallet onboarding card."""
        anon = Client()
        resp = anon.post(
            reverse("register"),
            {
                "email": "newfounder@acme.io",
                "password1": "StrongVaultPass99!",
                "password2": "StrongVaultPass99!",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse("dashboard"))
        self.assertTrue(User.objects.filter(email="newfounder@acme.io").exists())

        dash = anon.get(reverse("dashboard"))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, "Set Up Your Non-Custodial Gno.land Wallet")
        self.assertContains(dash, "https://adena.app")
        self.assertContains(dash, "https://faucet.gno.land")

    def test_wallet_persistent_binding_between_email_and_adena(self):
        """
        Signing up with email+password and linking an Adena wallet must persist in WalletLink
        so logging in later via EITHER email+password OR Adena Wallet lands on the exact same account and data.
        """
        from .models import WalletLink

        email_client = Client()
        email_client.post(
            reverse("register"),
            {
                "email": "unified@acme.io",
                "password1": "UnifiedPass99!",
                "password2": "UnifiedPass99!",
            },
        )
        email_user = User.objects.get(email="unified@acme.io")

        # Create a draft while logged in via email
        InvoiceVaultEntry.objects.create(
            user=email_user,
            document_name="email_created_draft.pdf",
            fingerprint="6" * 64,
            submitter_address="g1-pending-wallet",
            status="LOCAL_DRAFT",
        )

        # Link Adena wallet to this email account
        sk = ecdsa.SigningKey.generate(curve=ecdsa.SECP256k1)
        adena_wallet = pubkey_to_gno_address(sk.get_verifying_key().to_string("compressed"))
        link_resp = email_client.post(
            reverse("api_wallet_connect"),
            data={"address": adena_wallet},
            content_type="application/json",
        )
        self.assertEqual(link_resp.status_code, 200)
        self.assertTrue(WalletLink.objects.filter(user=email_user, wallet_address=adena_wallet).exists())

        # Log out, then log back in using signed Adena wallet ONLY
        email_client.logout()
        _, payload = _make_signed_wallet_payload(email_client, sk)
        w_resp = email_client.post(
            reverse("api_wallet_login"),
            data=payload,
            content_type="application/json",
        )
        self.assertEqual(w_resp.status_code, 200)

        # Must land on the SAME email_user and see the email-created draft!
        dash_via_wallet = email_client.get(reverse("dashboard"))
        self.assertEqual(dash_via_wallet.status_code, 200)
        self.assertContains(dash_via_wallet, "email_created_draft.pdf")
        self.assertNotContains(dash_via_wallet, "Set Up Your Non-Custodial Gno.land Wallet")

        # Log out, then log back in with email+password: wallet link must still be remembered
        email_client.logout()
        email_client.login(username="unified@acme.io", password="UnifiedPass99!")
        dash_via_email = email_client.get(reverse("dashboard"))
        self.assertEqual(dash_via_email.status_code, 200)
        self.assertNotContains(dash_via_email, "Set Up Your Non-Custodial Gno.land Wallet")

    @patch("django_app.views.fetch_wallet_portfolio_onchain")
    def test_decentralized_onchain_dashboard_hydration(self, mock_portfolio):
        """Even with an empty local DB, logging in with a wallet pulls live records from Gno.land u/<addr>."""
        mock_portfolio.return_value = {
            "issued": [
                {
                    "document_name": "invoice_apex_design_101.pdf",
                    "fingerprint_prefix": "53ed60e76da2",
                    "counterparty": "Public",
                    "amount": "0.000000 GNOT",
                    "status": "ISSUED",
                    "timestamp": "1795950480",
                    "role": "issued",
                }
            ],
            "received": [],
        }
        w_client = Client()
        _, payload = _make_signed_wallet_payload(w_client)
        resp_login = w_client.post(
            reverse("api_wallet_login"),
            data=payload,
            content_type="application/json",
        )
        self.assertEqual(resp_login.status_code, 200)

        # Dashboard should hydrate the on-chain invoice directly from u/<addr>
        dash = w_client.get(reverse("dashboard"))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, "On-Chain Portfolio (Live from Gno.land)")
        self.assertContains(dash, "invoice_apex_design_101.pdf")

    def test_dashboard_role_separation_issuer_vs_recipient(self):
        """Issuer only sees Notify Client / Void; recipient only sees Accept Terms / Pay."""
        from django_app.models import WalletLink

        issuer_addr = "g1ryq6ldrlwtsvp0mhs5r8g7qflp2upe4lw57zk2"
        recipient_addr = "g12uesl2nr27jh8q63x06lrpwarrndwsngm2u3d6"
        fp = "a" * 64
        issuer_user = User.objects.create_user(username="issuer_role_test", password="pw")
        recipient_user = User.objects.create_user(username="recipient_role_test", password="pw")
        WalletLink.objects.create(user=issuer_user, wallet_address=issuer_addr)
        WalletLink.objects.create(user=recipient_user, wallet_address=recipient_addr)

        InvoiceVaultEntry.objects.create(
            user=issuer_user,
            fingerprint=fp,
            document_name="role_check.pdf",
            submitter_address=issuer_addr,
            recipient_address=recipient_addr,
            amount_ugnot=1_000_000,
            tx_hash="B" * 64,
            status="ISSUED",
        )

        # Issuer view: sees Notify Client & Void buttons, NOT Accept Terms
        self.client.force_login(issuer_user)
        issuer_resp = self.client.get(reverse("dashboard") + "?tab=issued")
        self.assertEqual(issuer_resp.status_code, 200)
        self.assertContains(issuer_resp, 'onclick="openNotifyModal(')
        self.assertContains(issuer_resp, 'onclick="handleVoidInvoice(')
        self.assertNotContains(issuer_resp, 'onclick="handleAcceptInvoice(')

        # Recipient view: sees Accept Terms button, NOT Notify Client or Void
        self.client.force_login(recipient_user)
        rec_resp = self.client.get(reverse("dashboard") + "?tab=received")
        self.assertEqual(rec_resp.status_code, 200)
        self.assertContains(rec_resp, 'onclick="handleAcceptInvoice(')
        self.assertNotContains(rec_resp, 'onclick="openNotifyModal(')
        self.assertNotContains(rec_resp, 'onclick="handleVoidInvoice(')
