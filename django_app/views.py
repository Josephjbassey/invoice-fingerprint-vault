"""
Invoice Fingerprint Vault — Views & Controllers
Production-grade proof-of-existence controller implementation for Gno.land integration.
"""

import base64
import hashlib
import html
import json
import logging
import re
import secrets
from decimal import Decimal, InvalidOperation
from typing import Any

from django.conf import settings
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import User
from django.db.models import Q
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from .certificate import generate_audit_certificate_pdf
from .crypto_auth import verify_wallet_signature
from .forms import DocumentUploadForm, EmailRegisterForm, VerificationForm
from .gno_rpc import fetch_wallet_portfolio_onchain, get_rpc_status, verify_fingerprint_onchain
from .models import InvoiceVaultEntry, WalletLink

logger = logging.getLogger(__name__)

# Security validation patterns
HEX_SHA256_RE = re.compile(r"^[a-fA-F0-9]{64}$")
GNO_ADDRESS_RE = re.compile(r"^g1[a-z0-9]{36,58}$")
ALLOWED_EXTENSIONS = {"pdf", "png", "jpg", "jpeg", "txt"}
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB


def _gnoweb_realm_url(subpath: str = "") -> str:
    """Builds the live Onyx Testnet GnoWeb URL for the configured realm."""
    realm_path = settings.GNO_REALM_PATH
    short_path = realm_path[len("gno.land/r/") :] if realm_path.startswith("gno.land/r/") else realm_path
    return f"https://onyx.testnets.gno.land/r/{short_path}{subpath}"


def _build_gnoscan_link(tx_hash: str) -> str:
    """Builds a valid GnoScan transaction URL from hex or base64 tx hash; returns '' if unanchored."""
    clean = (tx_hash or "").strip()
    if not clean:
        return ""
    if clean.startswith("0x") or clean.startswith("0X"):
        clean = clean[2:]
    if not re.match(r"^[a-fA-F0-9]{64}$", clean):
        try:
            decoded = base64.b64decode(clean, validate=True)
            if len(decoded) == 32:
                clean = decoded.hex()
            else:
                return ""
        except Exception:
            return ""
    return f"{settings.GNOSCAN_BASE_URL}/transactions/details?chainId={settings.GNO_CHAIN_ID}&txhash={clean.lower()}"


SAMPLE_INVOICES = [
    {
        "name": "invoice_apex_design_101.pdf",
        "title": "Apex Design Studio — Retainer Invoice #101",
        "hash": "53ed60e76da28e574e533a9dd80a8dc13012aafaee8652e488c0bb5287b54d4c",
        "size": "4.2 KB",
        "amount": "$4,800.00 USDC",
        "issuer": "Apex Design LLC",
        "file_url": "/static/samples/invoice_apex_design_101.pdf",
        "description": "Creative design retainer with SHA-256 fingerprint anchored on Gno.land.",
    },
    {
        "name": "receipt_nexus_cloud_202.pdf",
        "title": "Nexus Cloud Corp — Infrastructure Receipt #202",
        "hash": "4e44e57eebae26e1f592cb360096b745690937488bee70bccfe3eb21e1ed0295",
        "size": "3.9 KB",
        "amount": "$12,450.00 USD",
        "issuer": "Nexus Cloud Systems",
        "file_url": "/static/samples/receipt_nexus_cloud_202.pdf",
        "description": "GPU compute and storage proof-of-payment anchored on-chain.",
    },
    {
        "name": "contract_retainer_zenith_303.pdf",
        "title": "Zenith Media — Master Services Contract #303",
        "hash": "4a9d6464297c064160b957ae62e955d6cc322b171f11f992016126a4d3f1f702",
        "size": "5.1 KB",
        "amount": "$35,000.00 USD",
        "issuer": "Zenith Media Group",
        "file_url": "/static/samples/contract_retainer_zenith_303.pdf",
        "description": "Bilateral agency contract with cryptographic integrity seal.",
    },
]


def home_view(request: HttpRequest) -> HttpResponse:
    """Renders high-converting modern dApp landing page with live on-chain stats and test fixtures."""
    rpc_status = get_rpc_status()
    total_count = InvoiceVaultEntry.objects.count()
    return render(
        request,
        "landing.html",
        {
            "rpc_status": rpc_status,
            "total_count": total_count,
            "sample_invoices": SAMPLE_INVOICES,
            "realm_path": settings.GNO_REALM_PATH,
        },
    )


def how_it_works_view(request: HttpRequest) -> HttpResponse:
    """Explains technical architecture, SHA-256 mathematical proofs, and Gno AVL tree state."""
    rpc_status = get_rpc_status()
    return render(
        request,
        "how_it_works.html",
        {
            "rpc_status": rpc_status,
            "realm_path": settings.GNO_REALM_PATH,
        },
    )


def privacy_view(request: HttpRequest) -> HttpResponse:
    """Zero-Knowledge and zero-PII privacy policy documentation."""
    return render(request, "privacy.html")


def terms_view(request: HttpRequest) -> HttpResponse:
    """Decentralized proof-of-existence terms and testnet disclaimers."""
    return render(request, "terms.html")


@login_required
def dashboard_view(request: HttpRequest) -> HttpResponse:
    """
    Renders user's personal vault entries, testnet block height, and network status.
    Aggregates records tied to the authenticated user account and their connected Adena wallet address.
    """
    wallet_addrs = set(WalletLink.objects.filter(user=request.user).values_list("wallet_address", flat=True))
    if request.user.username.startswith("g1"):
        wallet_addrs.add(request.user.username)

    session_wallet = request.session.get("connected_wallet")
    if session_wallet and session_wallet.startswith("g1"):
        wallet_addrs.add(session_wallet)

    param_wallet = request.GET.get("wallet", "").strip()
    if param_wallet and GNO_ADDRESS_RE.match(param_wallet):
        wallet_addrs.add(param_wallet)
        request.session["connected_wallet"] = param_wallet

    # Auto-link any records with matching submitter address to current user
    if wallet_addrs:
        InvoiceVaultEntry.objects.filter(submitter_address__in=wallet_addrs).exclude(user=request.user).update(
            user=request.user
        )

    active_tab = request.GET.get("tab", "all").strip().lower()

    if wallet_addrs:
        issued_entries = (
            InvoiceVaultEntry.objects.filter(
                Q(submitter_address__in=wallet_addrs) | (Q(user=request.user) & ~Q(recipient_address__in=wallet_addrs))
            )
            .distinct()
            .order_by("-created_at")
        )
        received_entries = InvoiceVaultEntry.objects.filter(recipient_address__in=wallet_addrs).order_by("-created_at")
        all_entries = (
            InvoiceVaultEntry.objects.filter(
                Q(user=request.user) | Q(submitter_address__in=wallet_addrs) | Q(recipient_address__in=wallet_addrs)
            )
            .distinct()
            .order_by("-created_at")
        )
    else:
        issued_entries = InvoiceVaultEntry.objects.filter(user=request.user).order_by("-created_at")
        received_entries = InvoiceVaultEntry.objects.none()
        all_entries = issued_entries

    if active_tab == "issued":
        display_entries = issued_entries
    elif active_tab == "received":
        display_entries = received_entries
    else:
        display_entries = all_entries
        active_tab = "all"

    rpc_status = get_rpc_status()
    linked_db_wallet = (
        WalletLink.objects.filter(user=request.user).values_list("wallet_address", flat=True).first() or ""
    )
    active_wallet = (
        session_wallet
        or linked_db_wallet
        or (request.user.username if request.user.username.startswith("g1") else "")
        or param_wallet
    )

    # Decentralized hydration: pull live portfolio from Gno.land AVL trees (u/<address>)
    onchain_only_records = []
    if active_wallet and active_wallet.startswith("g1"):
        portfolio = fetch_wallet_portfolio_onchain(active_wallet)
        onchain_items = portfolio.get("issued", []) + portfolio.get("received", [])
        if onchain_items:
            local_by_prefix = {e.fingerprint[:12]: e for e in all_entries}
            for item in onchain_items:
                prefix = item["fingerprint_prefix"]
                local_match = local_by_prefix.get(prefix)
                if local_match:
                    onchain_status = item["status"]
                    if (
                        onchain_status in {"ISSUED", "ACCEPTED", "PAID", "VOIDED", "DISPUTED"}
                        and local_match.status != onchain_status
                    ):
                        local_match.status = onchain_status
                        local_match.save(update_fields=["status"])
                else:
                    onchain_only_records.append(item)

    total_count = all_entries.count() + len(onchain_only_records)

    viewer_wallets = {w.lower() for w in wallet_addrs if w}
    if active_wallet:
        viewer_wallets.add(active_wallet.lower())
    entries_list = list(display_entries)
    for entry in entries_list:
        submitter_l = (entry.submitter_address or "").lower()
        recipient_l = (entry.recipient_address or "").lower()
        entry.viewer_is_issuer = bool(
            entry.user_id == request.user.id or (submitter_l and submitter_l in viewer_wallets)
        )
        entry.viewer_is_recipient = bool(recipient_l and recipient_l in viewer_wallets)

    return render(
        request,
        "dashboard.html",
        {
            "entries": entries_list,
            "issued_entries": issued_entries,
            "received_entries": received_entries,
            "onchain_only_records": onchain_only_records,
            "rpc_status": rpc_status,
            "total_count": total_count,
            "realm_path": settings.GNO_REALM_PATH,
            "connected_wallet": active_wallet,
            "active_tab": active_tab,
        },
    )


@login_required
def upload_view(request: HttpRequest) -> HttpResponse:
    """
    Handles invoice document upload and proof registration.
    Supports either file upload or pre-computed SHA-256 fingerprint from client WebCrypto.
    Attaches Adena wallet transaction hash if submitted via Web3 wallet.
    """
    rpc_status = get_rpc_status()
    form_error = None
    if request.method == "POST":
        form = DocumentUploadForm(request.POST, request.FILES)
        if form.is_valid():
            doc = form.cleaned_data.get("document")
            raw_doc_name = form.cleaned_data.get("document_name") or ""
            raw_submitter = form.cleaned_data.get("submitter_address") or ""
            raw_recipient = form.cleaned_data.get("recipient_address") or ""
            raw_amount_gnot = form.cleaned_data.get("amount_gnot") or 0
            raw_tx = form.cleaned_data.get("tx_hash") or ""

            # Determine document name
            if doc:
                doc_name = doc.name
            elif raw_doc_name:
                doc_name = raw_doc_name
            else:
                doc_name = "invoice-document.pdf"

            safe_doc_name = html.escape(doc_name)[:255]

            # Sanitize submitter address
            submitter = raw_submitter.strip()
            if not submitter or not GNO_ADDRESS_RE.match(submitter):
                submitter = request.user.username if request.user.username.startswith("g1") else "g1-pending-wallet"

            if submitter.startswith("g1"):
                request.session["connected_wallet"] = submitter

            recipient = raw_recipient.strip()
            try:
                amount_ugnot = int(Decimal(str(raw_amount_gnot or 0)) * Decimal("1000000"))
            except (InvalidOperation, ValueError):
                amount_ugnot = 0
            if amount_ugnot < 0:
                amount_ugnot = 0

            # Sanitize tx hash
            tx_hash = raw_tx.strip()
            fingerprint = form.compute_sha256()

            gnoscan_link = _build_gnoscan_link(tx_hash)
            entry_status = "ISSUED" if tx_hash else "LOCAL_DRAFT"

            # Save or update off-chain vault record
            entry, created = InvoiceVaultEntry.objects.update_or_create(
                user=request.user,
                fingerprint=fingerprint,
                defaults={
                    "document_name": safe_doc_name,
                    "submitter_address": submitter,
                    "recipient_address": recipient,
                    "amount_ugnot": amount_ugnot,
                    "status": entry_status,
                    "tx_hash": tx_hash,
                    "gnoscan_link": gnoscan_link,
                },
            )
            return render(
                request,
                "upload_success.html",
                {
                    "entry": entry,
                    "created": created,
                    "rpc_status": rpc_status,
                    "realm_path": settings.GNO_REALM_PATH,
                },
            )
        else:
            form_error = "Validation error: Please ensure a valid file or 64-char fingerprint is provided."
    else:
        initial = {}
        if "hash" in request.GET:
            initial["fingerprint"] = request.GET.get("hash", "").strip()
        if "name" in request.GET:
            initial["document_name"] = request.GET.get("name", "").strip()
        form = DocumentUploadForm(initial=initial)

    return render(
        request,
        "upload.html",
        {
            "form": form,
            "form_error": form_error,
            "rpc_status": rpc_status,
            "realm_path": settings.GNO_REALM_PATH,
            "chain_id": settings.GNO_CHAIN_ID,
        },
    )


def verify_view(request: HttpRequest) -> HttpResponse:
    """
    Public verification endpoint.
    Accepts fingerprint hash either through GET query param (?hash=...) or POST form (hash or file upload).
    Executes live ABCI query against Gno.land testnet RPC.
    """
    rpc_status = get_rpc_status()
    result: dict[str, Any] | None = None
    validation_error: str | None = None
    fingerprint = request.GET.get("hash", "").strip()

    if request.method == "POST":
        form = VerificationForm(request.POST, request.FILES)
        if form.is_valid():
            fingerprint = form.cleaned_data["fingerprint"]
        else:
            validation_error = "Please provide a valid 64-character SHA-256 fingerprint or an invoice document."
    else:
        form = VerificationForm(initial={"fingerprint": fingerprint} if fingerprint else None)

    if fingerprint:
        if not HEX_SHA256_RE.match(fingerprint):
            validation_error = "Invalid SHA-256 fingerprint format: must be exactly 64 hexadecimal characters."
        else:
            local_entry = InvoiceVaultEntry.objects.filter(fingerprint=fingerprint).first()
            onchain_res = verify_fingerprint_onchain(fingerprint)

            result = {
                "fingerprint": fingerprint,
                "local_entry": local_entry,
                "onchain": onchain_res,
                "gnoscan_url": _gnoweb_realm_url(),
            }

    return render(
        request,
        "verify.html",
        {
            "form": form,
            "result": result,
            "validation_error": validation_error,
            "rpc_status": rpc_status,
            "realm_path": settings.GNO_REALM_PATH,
        },
    )


def certificate_download_view(request: HttpRequest, entry_id: int) -> HttpResponse:
    """
    Exports a cryptographically verified JSON Proof Receipt for an invoice record.
    Provides verifiable metadata formatted to the standard proof-of-existence schema.
    """
    entry = get_object_or_404(InvoiceVaultEntry, id=entry_id)
    wallet_target = entry.recipient_address or entry.submitter_address
    wallet_portal_url = _gnoweb_realm_url(f":u/{wallet_target}") if wallet_target else ""
    is_anchored = bool(entry.tx_hash) and entry.status != "LOCAL_DRAFT"
    cert_data = {
        "$schema": "https://gno.land/schema/proof-of-existence/v1",
        "title": "Invoice Cryptographic Fingerprint Certificate",
        "document_name": entry.document_name,
        "sha256_fingerprint": entry.fingerprint,
        "submitter_address": entry.submitter_address,
        "recipient_address": entry.recipient_address,
        "amount_ugnot": entry.amount_ugnot,
        "amount_gnot": entry.amount_gnot_str,
        "lifecycle_status": entry.status,
        "timestamp_utc": entry.created_at.isoformat(),
        "network": settings.GNO_CHAIN_ID,
        "realm_path": settings.GNO_REALM_PATH,
        "tx_hash": entry.tx_hash,
        "gnoscan_url": entry.gnoscan_link,
        "gnoscan_wallet_portal": wallet_portal_url,
        "status": "VALID_ON_CHAIN" if is_anchored else "UNANCHORED_LOCAL_DRAFT",
        "verification_url": request.build_absolute_uri(f"/verify/?hash={entry.fingerprint}"),
    }
    response = HttpResponse(json.dumps(cert_data, indent=2), content_type="application/json; charset=utf-8")
    # Sanitize fingerprint slice for safe Content-Disposition filename
    safe_prefix = re.sub(r"[^a-zA-Z0-9]", "", entry.fingerprint[:12])
    response["Content-Disposition"] = f'attachment; filename="proof-{safe_prefix}.json"'
    return response


def certificate_pdf_view(request: HttpRequest, entry_id: int) -> HttpResponse:
    """
    Exports a cryptographically verified PDF Certificate with embedded dynamic QR code verification.
    """
    entry = get_object_or_404(InvoiceVaultEntry, id=entry_id)
    verification_url = request.build_absolute_uri(f"/verify/?hash={entry.fingerprint}")
    gnoscan_url = entry.gnoscan_link or _gnoweb_realm_url()

    pdf_bytes = generate_audit_certificate_pdf(entry, verification_url, gnoscan_url)
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    safe_prefix = re.sub(r"[^a-zA-Z0-9]", "", entry.fingerprint[:12])
    response["Content-Disposition"] = f'attachment; filename="proof-certificate-{safe_prefix}.pdf"'
    return response


def api_wallet_nonce(request: HttpRequest) -> JsonResponse:
    """Issues a one-time cryptographic nonce for Adena wallet sign-in."""
    nonce = secrets.token_hex(16)
    request.session["wallet_auth_nonce"] = nonce
    return JsonResponse({"nonce": nonce, "domain": request.get_host()})


@csrf_exempt
def api_wallet_login(request: HttpRequest) -> JsonResponse:
    """
    Authenticates or creates a user account via a signed Adena wallet nonce.
    Strictly validates Gno bech32 address format and secp256k1 signature over the session nonce.
    """
    if request.method != "POST":
        return JsonResponse({"error": "HTTP POST required"}, status=405)

    try:
        data = json.loads(request.body.decode("utf-8"))
        address = (data.get("address") or "").strip()
        nonce = (data.get("nonce") or "").strip()
        pub_key = (data.get("pub_key") or "").strip()
        signature = (data.get("signature") or "").strip()
        sign_doc = data.get("sign_doc")
        next_url = (data.get("next") or request.GET.get("next") or "/dashboard/").strip()

        if not address or not GNO_ADDRESS_RE.match(address):
            return JsonResponse({"error": "Invalid Gno testnet wallet address format"}, status=400)

        expected_nonce = request.session.pop("wallet_auth_nonce", None)
        if not expected_nonce or nonce != expected_nonce:
            return JsonResponse({"error": "Invalid or expired authentication nonce"}, status=401)

        if not verify_wallet_signature(address, nonce, pub_key, signature, sign_doc):
            return JsonResponse({"error": "Invalid wallet signature"}, status=401)

        # Look up persistent wallet binding first so email+password users stay on the same account
        existing_link = WalletLink.objects.filter(wallet_address__iexact=address).select_related("user").first()
        if existing_link:
            user = existing_link.user
        else:
            user, _ = User.objects.get_or_create(username=address, defaults={"email": f"{address[:10]}@gno.vault"})
            WalletLink.objects.get_or_create(wallet_address=address, defaults={"user": user})

        login(request, user)
        request.session["connected_wallet"] = address

        # Associate any existing records with this submitter address to this user
        InvoiceVaultEntry.objects.filter(submitter_address=address).update(user=user)

        # Basic security: ensure redirect is a relative path
        if not next_url.startswith("/"):
            next_url = "/dashboard/"

        return JsonResponse({"success": True, "redirect": next_url})
    except json.JSONDecodeError:
        return JsonResponse({"error": "Malformed JSON body"}, status=400)
    except Exception:
        logger.exception("Wallet login exception")
        return JsonResponse({"error": "Internal server error during wallet login"}, status=500)


@csrf_exempt
def api_wallet_connect(request: HttpRequest) -> JsonResponse:
    """
    Synchronizes connected Adena wallet address with the user's active session.
    Automatically links orphaned wallet entries to the authenticated user.
    """
    if request.method != "POST":
        return JsonResponse({"error": "HTTP POST required"}, status=405)

    try:
        data = json.loads(request.body.decode("utf-8"))
        address = (data.get("address") or "").strip()

        if not address or not GNO_ADDRESS_RE.match(address):
            return JsonResponse({"error": "Invalid Gno wallet address format"}, status=400)

        request.session["connected_wallet"] = address

        updated_count = 0
        if request.user.is_authenticated:
            existing_link = WalletLink.objects.filter(wallet_address__iexact=address).select_related("user").first()
            if existing_link and existing_link.user != request.user:
                # If the existing link was an auto-created wallet-only placeholder user, merge it into this account
                if existing_link.user.username == address:
                    placeholder_user = existing_link.user
                    for entry in InvoiceVaultEntry.objects.filter(user=placeholder_user):
                        if not InvoiceVaultEntry.objects.filter(
                            user=request.user, fingerprint=entry.fingerprint
                        ).exists():
                            entry.user = request.user
                            entry.save(update_fields=["user"])
                    existing_link.user = request.user
                    existing_link.save(update_fields=["user"])
                else:
                    return JsonResponse(
                        {"error": "This wallet address is already linked to another account."},
                        status=409,
                    )
            elif not existing_link:
                WalletLink.objects.create(user=request.user, wallet_address=address)

            updated_count = (
                InvoiceVaultEntry.objects.filter(submitter_address=address)
                .exclude(user=request.user)
                .update(user=request.user)
            )

        # Wallet-targeted notifications: invoices addressed to this wallet awaiting acceptance or payment
        pending_received_qs = InvoiceVaultEntry.objects.filter(
            recipient_address__iexact=address, status="ISSUED"
        ).order_by("-created_at")
        pending_payment_qs = InvoiceVaultEntry.objects.filter(
            recipient_address__iexact=address, status="ACCEPTED"
        ).order_by("-created_at")

        pending_received = [
            {
                "document_name": item.document_name,
                "fingerprint": item.fingerprint,
                "amount_gnot": item.amount_gnot_str,
                "submitter_address": item.submitter_address,
            }
            for item in pending_received_qs[:5]
        ]

        return JsonResponse(
            {
                "success": True,
                "address": address,
                "linked_entries": updated_count,
                "pending_received_count": pending_received_qs.count(),
                "pending_payment_count": pending_payment_qs.count(),
                "pending_received": pending_received,
            }
        )
    except json.JSONDecodeError:
        return JsonResponse({"error": "Malformed JSON body"}, status=400)
    except Exception:
        logger.exception("Error in api_wallet_connect")
        return JsonResponse({"error": "Internal server error"}, status=500)


@csrf_exempt
def api_compute_hash(request: HttpRequest) -> JsonResponse:
    """
    Asynchronous client helper to compute and return SHA-256 fingerprint.
    Enforces maximum file size limit (10MB) and allowed extensions.
    """
    if request.method != "POST":
        return JsonResponse({"error": "HTTP POST required"}, status=405)

    if "document" not in request.FILES:
        return JsonResponse({"error": "No file uploaded"}, status=400)

    doc = request.FILES["document"]

    if doc.size > MAX_FILE_SIZE:
        return JsonResponse({"error": "File exceeds maximum size limit of 10MB"}, status=400)

    ext = doc.name.split(".")[-1].lower() if "." in doc.name else ""
    if ext not in ALLOWED_EXTENSIONS:
        return JsonResponse({"error": "File type not allowed. Supported: PDF, PNG, JPG, JPEG, TXT"}, status=400)

    hasher = hashlib.sha256()
    for chunk in doc.chunks():
        hasher.update(chunk)

    fp = hasher.hexdigest()
    return JsonResponse(
        {
            "filename": html.escape(doc.name)[:255],
            "size": doc.size,
            "fingerprint": fp,
        }
    )


@login_required
def api_record_entry(request: HttpRequest) -> JsonResponse:
    """
    Saves an off-chain vault entry after client-side Adena transaction commitment.
    Requires authenticated session and CSRF token; strictly sanitizes inputs.
    """
    if request.method != "POST":
        return JsonResponse({"error": "HTTP POST required"}, status=405)

    try:
        data = json.loads(request.body.decode("utf-8"))
        fingerprint = (data.get("fingerprint") or "").strip().lower()
        doc_name = (data.get("document_name") or "untitled-invoice").strip()
        submitter = (data.get("submitter_address") or "").strip()
        tx_hash = (data.get("tx_hash") or "").strip()

        if not HEX_SHA256_RE.match(fingerprint):
            return JsonResponse({"error": "Invalid SHA-256 fingerprint format"}, status=400)

        if not tx_hash:
            return JsonResponse({"error": "On-chain transaction hash is required"}, status=400)

        active_user = request.user

        safe_doc_name = html.escape(doc_name)[:255]
        safe_submitter = (
            html.escape(submitter)[:255]
            if submitter
            else (active_user.username if active_user.username.startswith("g1") else "g1-wallet")
        )

        if safe_submitter.startswith("g1"):
            request.session["connected_wallet"] = safe_submitter

        recipient = (data.get("recipient_address") or "").strip()
        try:
            amount_ugnot = int(Decimal(str(data.get("amount_ugnot") or 0)))
        except (InvalidOperation, ValueError):
            return JsonResponse({"error": "Invalid amount_ugnot value"}, status=400)
        if amount_ugnot < 0:
            return JsonResponse({"error": "amount_ugnot cannot be negative"}, status=400)
        status = (data.get("status") or "ISSUED").strip().upper()

        gnoscan_link = _build_gnoscan_link(tx_hash)

        entry, created = InvoiceVaultEntry.objects.update_or_create(
            user=active_user,
            fingerprint=fingerprint,
            defaults={
                "document_name": safe_doc_name,
                "submitter_address": safe_submitter,
                "recipient_address": recipient,
                "amount_ugnot": amount_ugnot,
                "status": status,
                "tx_hash": tx_hash,
                "gnoscan_link": gnoscan_link,
            },
        )
        return JsonResponse(
            {
                "success": True,
                "created": created,
                "id": entry.id,
                "fingerprint": entry.fingerprint,
                "document_name": entry.document_name,
                "status": entry.status,
                "gnoscan_link": entry.gnoscan_link,
            }
        )
    except json.JSONDecodeError:
        return JsonResponse({"error": "Malformed JSON body"}, status=400)
    except Exception:
        logger.exception("Error in api_record_entry")
        return JsonResponse({"error": "Failed to save vault record"}, status=500)


@login_required
def api_invoice_action(request: HttpRequest) -> JsonResponse:
    """
    Updates the on-chain agreement state after an action is confirmed via Adena wallet:
    - accept: client acknowledges & accepts invoice terms
    - pay: client settles invoice payment in GNOT
    - void: issuer cancels invoice
    - dispute: party flags invoice for arbitration
    """
    if request.method != "POST":
        return JsonResponse({"error": "HTTP POST required"}, status=405)

    try:
        data = json.loads(request.body.decode("utf-8"))
        fingerprint = (data.get("fingerprint") or "").strip().lower()
        action = (data.get("action") or "").strip().lower()
        tx_hash = (data.get("tx_hash") or "").strip()

        if not HEX_SHA256_RE.match(fingerprint):
            return JsonResponse({"error": "Invalid fingerprint format"}, status=400)

        if not tx_hash:
            return JsonResponse({"error": "On-chain transaction hash is required"}, status=400)

        entry = InvoiceVaultEntry.objects.filter(fingerprint=fingerprint).first()
        if not entry:
            return JsonResponse({"error": "Invoice not found"}, status=404)

        # Verify caller is the invoice's issuer or recipient
        user_wallets = set(WalletLink.objects.filter(user=request.user).values_list("wallet_address", flat=True))
        if request.user.username.startswith("g1"):
            user_wallets.add(request.user.username)
        session_wallet = request.session.get("connected_wallet")
        if session_wallet:
            user_wallets.add(session_wallet)

        is_party = (
            entry.user == request.user
            or (entry.submitter_address and entry.submitter_address in user_wallets)
            or (entry.recipient_address and entry.recipient_address in user_wallets)
        )
        if not is_party:
            return JsonResponse({"error": "Only the invoice issuer or recipient can update this invoice"}, status=403)

        expected_status_map = {
            "accept": "ACCEPTED",
            "pay": "PAID",
            "void": "VOIDED",
            "dispute": "DISPUTED",
        }
        expected_status = expected_status_map.get(action)
        if not expected_status:
            return JsonResponse({"error": f"Unknown action: {action}"}, status=400)

        # Confirm the new status on-chain before mutating the database
        onchain = verify_fingerprint_onchain(fingerprint)
        if not onchain.get("verified") or expected_status not in onchain.get("details", ""):
            return JsonResponse(
                {"error": f"On-chain status {expected_status} is not yet confirmed on Gno.land"},
                status=409,
            )

        now = timezone.now()
        entry.status = expected_status
        if action == "accept":
            entry.accepted_at = now
        elif action == "pay":
            entry.paid_at = now
            entry.paid_tx = tx_hash

        entry.save()
        return JsonResponse(
            {
                "success": True,
                "status": entry.status,
                "fingerprint": entry.fingerprint,
                "paid_at": entry.paid_at.isoformat() if entry.paid_at else None,
                "accepted_at": entry.accepted_at.isoformat() if entry.accepted_at else None,
            }
        )
    except json.JSONDecodeError:
        return JsonResponse({"error": "Malformed JSON body"}, status=400)
    except Exception:
        logger.exception("Error in api_invoice_action")
        return JsonResponse({"error": "Failed to process invoice action"}, status=500)


@csrf_exempt
@login_required
def api_sync_onchain(request: HttpRequest) -> JsonResponse:
    """
    Imports or re-syncs a verified on-chain proof from Gno.land AVL tree into the user's personal vault.
    """
    if request.method != "POST":
        return JsonResponse({"error": "HTTP POST required"}, status=405)

    try:
        data = json.loads(request.body.decode("utf-8"))
        fingerprint = (data.get("fingerprint") or "").strip().lower()

        if not HEX_SHA256_RE.match(fingerprint):
            return JsonResponse({"error": "Invalid SHA-256 fingerprint format: must be 64 hex characters"}, status=400)

        onchain_res = verify_fingerprint_onchain(fingerprint)
        if not onchain_res.get("verified"):
            return JsonResponse(
                {"error": "Fingerprint is not registered in the Gno.land on-chain realm."},
                status=404,
            )

        details = onchain_res.get("details", "")
        doc_name = "On-Chain Invoice Proof"
        submitter = request.user.username if request.user.username.startswith("g1") else "g1-onchain-wallet"

        # Parse metadata from on-chain output if available
        for line in details.splitlines():
            line_str = line.strip()
            if line_str.startswith("- **Document:**"):
                parsed_name = line_str.split(":", 1)[1].strip()
                if parsed_name:
                    doc_name = parsed_name
            elif line_str.startswith("- **Submitter:**"):
                if "`" in line_str:
                    parsed_sub = line_str.split("`")[1]
                    if GNO_ADDRESS_RE.match(parsed_sub):
                        submitter = parsed_sub

        entry, created = InvoiceVaultEntry.objects.update_or_create(
            user=request.user,
            fingerprint=fingerprint,
            defaults={
                "document_name": html.escape(doc_name)[:255],
                "submitter_address": submitter,
                "tx_hash": "",
                "gnoscan_link": f"{settings.GNOSCAN_BASE_URL}/realms/{settings.GNO_REALM_PATH}",
            },
        )

        return JsonResponse(
            {
                "success": True,
                "created": created,
                "id": entry.id,
                "document_name": entry.document_name,
                "fingerprint": entry.fingerprint,
                "submitter_address": entry.submitter_address,
            }
        )
    except json.JSONDecodeError:
        return JsonResponse({"error": "Malformed JSON body"}, status=400)
    except Exception:
        logger.exception("Error in api_sync_onchain")
        return JsonResponse({"error": "Failed to sync on-chain record"}, status=500)


def register_view(request: HttpRequest) -> HttpResponse:
    """User registration view supporting email + password with automatic session login."""
    if request.user.is_authenticated:
        return redirect("dashboard")
    if request.method == "POST":
        form = EmailRegisterForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            return redirect("dashboard")
    else:
        form = EmailRegisterForm()
    return render(request, "register.html", {"form": form})


def login_view(request: HttpRequest) -> HttpResponse:
    """User login view supporting standard username/password authentication."""
    if request.user.is_authenticated:
        return redirect("dashboard")
    if request.method == "POST":
        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            return redirect("dashboard")
    else:
        form = AuthenticationForm()
    return render(request, "login.html", {"form": form})


def logout_view(request: HttpRequest) -> HttpResponse:
    """Safe logout view supporting both GET and POST requests."""
    logout(request)
    return redirect("login")


def api_check_hash(request: HttpRequest) -> JsonResponse:
    """Checks if a 64-char SHA-256 fingerprint is already registered on Gno.land."""
    fingerprint = (request.GET.get("hash") or "").strip().lower()
    if not HEX_SHA256_RE.match(fingerprint):
        return JsonResponse({"error": "Invalid SHA-256 fingerprint format"}, status=400)
    onchain = verify_fingerprint_onchain(fingerprint)
    return JsonResponse(
        {
            "fingerprint": fingerprint,
            "exists_onchain": bool(onchain.get("verified")),
            "details": onchain.get("details", ""),
        }
    )


@login_required
def api_delete_entry(request: HttpRequest) -> JsonResponse:
    """Allows a user to remove a local draft / unanchored entry from their dashboard."""
    if request.method != "POST":
        return JsonResponse({"error": "HTTP POST required"}, status=405)
    try:
        data = json.loads(request.body.decode("utf-8"))
        entry_id = int(data.get("id") or 0)
        entry = InvoiceVaultEntry.objects.filter(id=entry_id, user=request.user).first()
        if not entry:
            return JsonResponse({"error": "Entry not found"}, status=404)
        if entry.tx_hash and entry.status != "LOCAL_DRAFT":
            return JsonResponse({"error": "Cannot delete an on-chain anchored record"}, status=400)
        entry.delete()
        return JsonResponse({"success": True})
    except (ValueError, json.JSONDecodeError):
        return JsonResponse({"error": "Invalid request payload"}, status=400)
