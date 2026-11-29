from django.http import HttpRequest

from .gno_rpc import get_rpc_status
from .models import WalletLink


def network_status(request: HttpRequest) -> dict:
    """Injects live Gno.land network RPC status and persistent linked wallet across all views."""
    linked_wallet = request.session.get("connected_wallet", "")
    if not linked_wallet and getattr(request, "user", None) and request.user.is_authenticated:
        if request.user.username.startswith("g1"):
            linked_wallet = request.user.username
        else:
            wl = WalletLink.objects.filter(user=request.user).first()
            if wl:
                linked_wallet = wl.wallet_address
    return {
        "rpc_status": get_rpc_status(),
        "linked_wallet_address": linked_wallet,
    }
