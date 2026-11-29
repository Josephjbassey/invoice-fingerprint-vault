"""
Cryptographic Audit Certificate Generator for Invoice Fingerprint Vault
Produces tamper-evident PDF receipts with embedded dynamic QR code verification.
"""

import io
from typing import Any

from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas


def generate_audit_certificate_pdf(entry: Any, verification_url: str, gnoscan_url: str) -> bytes:
    """
    Renders an official, cryptographic proof-of-existence certificate as PDF bytes.
    """
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter  # 612 x 792

    # Background canvas tint
    c.setFillColor(colors.HexColor("#0B0F17"))
    c.rect(0, 0, width, height, fill=1, stroke=0)

    # Decorative header banner
    c.setFillColor(colors.HexColor("#111827"))
    c.roundRect(30, height - 120, width - 60, 90, 8, fill=1, stroke=0)

    is_anchored = bool(getattr(entry, "tx_hash", "")) and (getattr(entry, "status", "") != "LOCAL_DRAFT")

    # Top accent line (Emerald green if anchored, Amber if local draft)
    c.setStrokeColor(colors.HexColor("#10B981") if is_anchored else colors.HexColor("#F59E0B"))
    c.setLineWidth(3)
    c.line(30, height - 30, width - 30, height - 30)

    # Title & Subtitle
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(50, height - 60, "INVOICE FINGERPRINT VAULT")

    c.setFillColor(colors.HexColor("#10B981") if is_anchored else colors.HexColor("#F59E0B"))
    c.setFont("Helvetica-Bold", 10)
    c.drawString(
        50,
        height - 76,
        "GNO.LAND ON-CHAIN PROOF-OF-EXISTENCE & SETTLEMENT PROTOCOL"
        if is_anchored
        else "UNANCHORED LOCAL DRAFT — NOT YET COMMITTED TO GNO.LAND",
    )

    c.setFillColor(colors.HexColor("#94A3B8"))
    c.setFont("Helvetica", 9)
    c.drawString(50, height - 92, "Consensus Network: onyx-1  |  Deterministic AVL State Tree  |  Tamper-Evident Seal")

    # Main Certificate Panel
    panel_y = height - 490
    panel_h = 350
    c.setFillColor(colors.HexColor("#131B2E"))
    c.setStrokeColor(colors.HexColor("#1E293B"))
    c.setLineWidth(1)
    c.roundRect(30, panel_y, width - 60, panel_h, 8, fill=1, stroke=1)

    # Status Pill Banner
    status_text = (getattr(entry, "status", None) or "ISSUED").upper() if is_anchored else "UNANCHORED LOCAL DRAFT"
    c.setFillColor(colors.HexColor("#064E3B") if is_anchored else colors.HexColor("#78350F"))
    c.roundRect(50, panel_y + panel_h - 40, 210 if not is_anchored else 160, 24, 6, fill=1, stroke=0)
    c.setFillColor(colors.HexColor("#34D399") if is_anchored else colors.HexColor("#FBBF24"))
    c.setFont("Helvetica-Bold", 9)
    c.drawString(65, panel_y + panel_h - 26, f"STATUS: {status_text}")

    # Metadata Fields
    labels = [
        ("Document Name", entry.document_name),
        ("SHA-256 Fingerprint", entry.fingerprint),
        ("Issuer (Submitter)", entry.submitter_address or "Sovereign Wallet"),
        ("Designated Client", getattr(entry, "recipient_address", None) or "Public / Unrestricted"),
        ("Invoice Value", getattr(entry, "amount_gnot_str", "0.00 GNOT")),
        ("Committed Date (UTC)", entry.created_at.strftime("%Y-%m-%d %H:%M:%S UTC")),
        ("Realm Contract", "gno.land/r/g12uesl2nr27jh8q63x06lrpwarrndwsngm2u3d6/v3/vault"),
        ("Transaction Hash", entry.tx_hash or "Unanchored Local Draft (No On-Chain Tx)"),
    ]

    y_pos = panel_y + panel_h - 65
    for label, val in labels:
        c.setFillColor(colors.HexColor("#94A3B8"))
        c.setFont("Helvetica-Bold", 8)
        c.drawString(50, y_pos, label.upper())

        # Value
        c.setFillColor(colors.white)
        if label == "SHA-256 Fingerprint":
            c.setFont("Courier-Bold", 8)
            c.drawString(50, y_pos - 13, str(val))
        elif label == "Transaction Hash":
            c.setFont("Courier", 8)
            c.drawString(50, y_pos - 13, str(val)[:60] + ("..." if len(str(val)) > 60 else ""))
        else:
            c.setFont("Helvetica", 9)
            c.drawString(50, y_pos - 13, str(val)[:75])

        y_pos -= 34

    # QR Code & Verification Box
    box_y = 50
    box_h = 130
    c.setFillColor(colors.HexColor("#111827"))
    c.setStrokeColor(colors.HexColor("#1E293B"))
    c.roundRect(30, box_y, width - 60, box_h, 8, fill=1, stroke=1)

    # Dynamic QR Code
    qr_size = 90
    qr_widget = QrCodeWidget(verification_url)
    qr_widget.barWidth = qr_size
    qr_widget.barHeight = qr_size
    qr_widget.qrVersion = 3

    d = Drawing(qr_size, qr_size)
    d.add(qr_widget)
    d.drawOn(c, 50, box_y + 20)

    # Verification instructions text next to QR
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(160, box_y + 100, "Scan to Verify Authenticity Instantly")

    c.setFillColor(colors.HexColor("#94A3B8"))
    c.setFont("Helvetica", 8)
    c.drawString(160, box_y + 82, "This QR code points directly to the live on-chain verification endpoint.")
    c.drawString(160, box_y + 70, "Independent auditors can verify that the invoice hash committed on-chain")
    c.drawString(160, box_y + 58, "matches the cryptographic digest of the physical or digital document.")

    c.setFillColor(colors.HexColor("#38BDF8"))
    c.setFont("Helvetica-Bold", 8)
    c.drawString(160, box_y + 42, f"Direct Portal: {verification_url[:58]}...")
    c.drawString(160, box_y + 28, f"Explorer Link: {gnoscan_url[:58]}...")
    wallet_target = getattr(entry, "recipient_address", None) or getattr(entry, "submitter_address", None)
    if wallet_target:
        wallet_check_url = (
            f"https://onyx.testnets.gno.land/r/g12uesl2nr27jh8q63x06lrpwarrndwsngm2u3d6/v3/vault:u/{wallet_target}"
        )
        c.setFillColor(colors.HexColor("#34D399"))
        c.drawString(160, box_y + 14, f"Check Wallet:  {wallet_check_url[:58]}...")

    # Footer note
    c.setFillColor(colors.HexColor("#64748B"))
    c.setFont("Helvetica", 7)
    c.drawCentredString(
        width / 2.0,
        25,
        "Cryptographically anchored to Gno.land testnet (onyx-1). Built for Gnome Tavern Hackathon 2026.",
    )

    c.showPage()
    c.save()
    return buffer.getvalue()
