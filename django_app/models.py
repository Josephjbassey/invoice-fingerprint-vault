from django.contrib.auth.models import User
from django.db import models


class InvoiceVaultEntry(models.Model):
    """Off-chain record of an invoice fingerprint and settlement agreement on Gno.land testnet."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="vault_entries")
    document_name = models.CharField(max_length=255)
    fingerprint = models.CharField(max_length=64, db_index=True)  # SHA-256 hex
    timestamp = models.DateTimeField(auto_now_add=True)
    submitter_address = models.CharField(max_length=255)  # Issuer Adena wallet address
    recipient_address = models.CharField(max_length=255, blank=True, default="")  # Client / Payer address
    amount_ugnot = models.BigIntegerField(default=0)  # In ugnot (1 GNOT = 1,000,000 ugnot)
    due_date = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=32, default="ISSUED")  # ISSUED, ACCEPTED, PAID, VOIDED, DISPUTED
    accepted_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    paid_tx = models.CharField(max_length=255, blank=True, default="")
    tx_hash = models.CharField(max_length=255, blank=True)  # Gno.land registration tx
    gnoscan_link = models.URLField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        unique_together = (("user", "fingerprint"),)

    def __str__(self):
        return f"{self.document_name} ({self.fingerprint[:16]}...) [{self.status}]"

    @property
    def amount_gnot_str(self) -> str:
        if self.amount_ugnot <= 0:
            return "0.00 GNOT"
        whole = self.amount_ugnot // 1_000_000
        frac = self.amount_ugnot % 1_000_000
        return f"{whole}.{frac:06d} GNOT"

    @property
    def amount_gnot_float(self) -> float:
        return self.amount_ugnot / 1_000_000.0


class WalletLink(models.Model):
    """Persistent 1-to-many binding between a Django User and their linked Gno.land wallet address(es)."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="linked_wallets")
    wallet_address = models.CharField(max_length=255, unique=True, db_index=True)
    linked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-linked_at",)

    def __str__(self):
        return f"{self.user.username} <-> {self.wallet_address}"
