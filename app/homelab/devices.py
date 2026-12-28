"""New devices on the network, from UniFi's client list (every
SIRISAI_NETWORK_DEVICE_WATCH_MINUTES, 5).

A device that joins and hasn't been seen before raises "New device:
Espressif on IoT" in the attention feed, with what UniFi knows about it
(hostname, maker, network or Wi-Fi, IP, MAC) and:
- **Name it**: gives it the name typed in, in UniFi itself, so it never
  alerts again. With no name, or when UniFi refuses, the card stays and says
  why (until NEXT_VERSION it took the hostname, told only SirisAI, and closed);
- **Block**: blocks its MAC in UniFi (works even once it has left). Needs
  the approval PIN when one is set.

The first check records everything already there without alerting. A device
UniFi first saw more than NEW_WITHIN_HOURS ago (24) isn't new, however long
it was away (a sleeping Apple TV, a phone on holiday): it's just reconnecting,
so it's recorded quietly, and an alert already raised for it is closed
(3.52). Neither is a device you've named in UniFi. Known
devices persist across restarts (KnownDeviceStore, shared with the Home
Assistant based `new_device_alert`, which stands down while this runs).
`network_name_device` names a device from chat, and SirisOS's Network watch
through POST /siris/hub/v1/network/{mac}/name; both reach UniFi too.
"""

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import httpx

from app.hub.attention import UnknownAction, action, register_action
from app.unifi.client import RenameRefused

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

NAMES_KEY = "network_device_names"
PREFIX = "unifi:"
NEW_WITHIN_HOURS = 24


def enabled(siris: "SirisAI") -> bool:
    return getattr(siris, "_unifi_client", None) is not None and siris.settings.network_device_watch_minutes > 0


def names(siris: "SirisAI") -> dict[str, str]:
    return dict(siris.state.get(NAMES_KEY) or {})


def describe(device: dict[str, Any]) -> str:
    return device.get("name") or device.get("hostname") or device.get("vendor") or "Unknown device"


def check(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any]:
    clients = siris._unifi_client.client_details()  # type: ignore[union-attr]
    known = {k for k in siris.known_devices.list_known() if k.startswith(PREFIX)}
    current = {PREFIX + c["mac"]: c for c in clients}
    if not known:
        siris.known_devices.mark_known(current)
        return {"baseline": len(current), "new": []}
    unseen = [current[k] for k in sorted(set(current) - known)]
    siris.known_devices.mark_known(PREFIX + d["mac"] for d in unseen)
    stamp = (now or datetime.now(UTC)).timestamp()
    new = [d for d in unseen if genuinely_new(d, stamp)]
    open_alerts = {i.get("key") for i in siris.attention.list("open") if str(i.get("key") or "").startswith("devices:new:")}
    for device in current.values():
        key = f"devices:new:{device['mac']}"
        if key in open_alerts and not genuinely_new(device, stamp):
            siris.attention.resolve_key(key, "Already known to UniFi")
    for device in new:
        where = device.get("ssid") or device.get("network") or ("wired" if device.get("wired") else "the network")
        facts = [
            f"Name in UniFi: {device['name']}" if device.get("name") else None,
            f"Hostname: {device['hostname']}" if device.get("hostname") else None,
            f"Maker: {device['vendor']}" if device.get("vendor") else None,
            f"{'Wired' if device.get('wired') else 'Wi-Fi'}: {where}",
            f"IP: {device['ip']}" if device.get("ip") else None,
            f"MAC: {device['mac']}",
        ]
        siris.attention.raise_item(
            f"devices:new:{device['mac']}",
            "alert",
            f"New device: {describe(device)} on {where}",
            source="devices",
            severity="attention",
            body="\n".join(f for f in facts if f) + "\nIf you don't recognise it, block it.",
            actions=[action("name", "Name it", "primary"), action("block", "Block", "danger", confirm=f"Block {describe(device)} ({device['mac']}) in UniFi?")],
            payload={"mac": device["mac"], "suggested_name": describe(device)},
        )
    return {"new": [{"mac": d["mac"], "name": describe(d)} for d in new], "checked_at": (now or datetime.now(UTC)).isoformat()}


def genuinely_new(device: dict[str, Any], now: float) -> bool:
    """New to the gateway itself, not just new to SirisAI's list: UniFi first
    saw it within NEW_WITHIN_HOURS, and nobody has named it in UniFi."""
    if device.get("name"):
        return False
    try:
        first = float(device.get("first_seen") or 0)
    except (TypeError, ValueError):
        first = 0
    return not first or now - first <= NEW_WITHIN_HOURS * 3600


def name_device(siris: "SirisAI", mac: str, name: str, trigger: str | None = None) -> dict[str, Any]:
    """Name it in UniFi, then here. Raises, and keeps nothing, when UniFi didn't take the name."""
    mac, name = mac.strip().lower(), " ".join(name.split())[:80]
    if not mac or not name:
        raise ValueError("Give the device's MAC and a name.")
    if siris._unifi_client is None:
        raise ValueError("UniFi isn't set up in SirisAI.")
    try:
        result = siris._unifi_client.rename_client(mac, name)
    except httpx.HTTPError as exc:
        from app.core import plain_errors

        raise RenameRefused(plain_errors.say(exc, "unifi_list_clients")) from exc
    if trigger:
        siris.audit.record("unifi_rename", {"mac": mac, "name": name}, result=result, trigger=trigger)
    kept = names(siris)
    kept[mac] = name
    siris.state.set(NAMES_KEY, kept)
    siris.known_devices.mark_known({PREFIX + mac} - siris.known_devices.list_known())
    return {"mac": mac, "name": name, "unifi": True}  # unifi: it has the name, for SirisOS to say so


def find_mac(siris: "SirisAI", what: str) -> str:
    """A MAC from a MAC, a name given here, or what UniFi calls it."""
    what = what.strip().lower()
    if what.count(":") == 5:
        return what
    for mac, name in names(siris).items():
        if name.lower() == what:
            return mac
    for device in siris._unifi_client.client_details():  # type: ignore[union-attr]
        if what in {str(device.get(k) or "").lower() for k in ("name", "hostname", "ip")}:
            return device["mac"]
    raise LookupError(f"No device called '{what}' is connected.")


def named(siris: "SirisAI", mac: str) -> None:
    """Named somewhere other than its card: close the card."""
    siris.attention.resolve_key(f"devices:new:{mac.strip().lower()}", "Named")


def _name(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    if not str(payload.get("body") or "").strip():
        raise UnknownAction("Type a name for it first.")
    result = name_device(siris, payload["mac"], payload["body"], trigger)
    return result, f"Named it {result['name']} in UniFi"


def _block(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    # By MAC (the classic stamgr command), so it works even if the device has
    # just left; unblock it in the UniFi app or SirisOS's network view.
    mac = payload["mac"]
    result = siris._unifi_client.set_blocked(mac, True)  # type: ignore[union-attr]
    siris.audit.record("unifi_block", {"mac": mac}, result=result, trigger=trigger)
    return result, f"Blocked {mac}"


register_action("devices", "name", _name)
register_action("devices", "block", _block)
