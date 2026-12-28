"""Thin client for a local UniFi controller's own "Integration API"
(API-key auth, generated locally: the controller's own UI at its LAN IP
-> Settings -> Control Plane -> Integrations -> Create API Key), per
developer.ui.com/network/integration.

Not the same key or product as UniFi's cloud "Site Manager API"
(https://api.ui.com, generated at unifi.ui.com -> Settings -> API):
that cloud key 401'd against this local API when first tried, and a
genuine local key was needed instead (live-tested 2026-09, both against
a real Cloud Gateway Ultra console). The cloud API is more limited too
-- devices only, no live client list -- so the local API is strictly
better when it's reachable, which it normally is for a homelab setup
running SirisAI on the same LAN.

Site scoping is real but indirect: the per-site endpoints below need the
site's internal id (a UUID, e.g. from GET /sites), not the human-readable
name/reference SIRISAI_UNIFI_SITE is configured with (default "default")
-- passing that name directly in the URL 400s. Resolved once via
`_resolve_site_id()` and cached for the client's lifetime.

This was kept read-only through milestone 57 for exactly that reason --
exact paths can shift across controller/UniFi OS versions, and there was
no real controller available to re-verify a write action against. Block, unblock and reconnect go through the classic stamgr command, as the
UniFi app does: the Integration API has no such actions.

restart_device() (a further milestone, again at explicit user request
after the same blast-radius warning was raised twice) is the highest-
consequence action in this file: unlike a client action, which affects
one device's own connection, restarting network infrastructure (an AP,
switch, or -- worst case -- the site's gateway/router) can disrupt
everyone on that segment, potentially including SirisAI's own
connectivity to the UniFi controller it's calling, for the length of a
full hardware reboot (on the order of a minute or more, not the few
seconds a Docker container restart takes). See
`UniFiRestartDeviceTool`'s own docstring (app/plugins/builtin/unifi.py)
for how that's reflected in its permission tier and its deliberate lack
of `verify()`.
"""

import re
import time
from datetime import UTC, datetime

import httpx

from app.core import patience

_MAC = re.compile(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}")


class RenameRefused(ValueError):
    """UniFi didn't take a client's new name; the message says why, for a person."""


class UniFiClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        site: str = "default",
        timeout: float = 10.0,
        verify_ssl: bool = True,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._site = site
        self._site_id: str | None = None
        self._macs: dict[str, str] = {}   # by client id, kept: a blocked client drops off the list
        self._client = patience.PatientClient(called="UniFi",
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            headers={"X-API-KEY": api_key, "Accept": "application/json"},
            verify=verify_ssl,
            transport=transport,
        )

    def _resolve_site_id(self) -> str:
        if self._site_id is not None:
            return self._site_id
        response = self._client.get(
            "/proxy/network/integration/v1/sites", params={"limit": 200}
        )
        response.raise_for_status()
        sites = self._unwrap(response.json())
        for entry in sites:
            if (
                entry.get("internalReference") == self._site
                or entry.get("name") == self._site
            ):
                self._site_id = entry["id"]
                return self._site_id
        known = [entry.get("internalReference") or entry.get("name") for entry in sites]
        raise ValueError(f"UniFi site '{self._site}' not found (known sites: {known})")

    def _all(self, what: str) -> list[dict]:
        """Every page (4.66): the API gives 200 at most, so anything past that was missing."""
        site_id = self._resolve_site_id()
        items: list[dict] = []
        for _ in range(50):
            response = self._client.get(f"/proxy/network/integration/v1/sites/{site_id}/{what}", params={"limit": 200, "offset": len(items)})
            response.raise_for_status()
            body = response.json()
            page = self._unwrap(body)
            items += page
            total = body.get("totalCount") if isinstance(body, dict) else None
            if len(page) < 200 or (isinstance(total, int) and len(items) >= total):
                break
        return items

    def list_devices(self) -> list[dict]:
        items = self._all("devices")
        return [
            {
                "id": item.get("id"),  # needed by restart_device()
                "name": item.get("name"),
                "model": item.get("model"),
                "state": item.get("state"),
            }
            for item in items
        ]

    def list_clients(self) -> list[dict]:
        items = self._all("clients")
        self._macs.update({i["id"]: i["macAddress"].lower() for i in items if i.get("id") and i.get("macAddress")})
        return [
            {
                "id": item.get("id"),  # needed by block_client()/unblock_client()
                "mac": (item.get("macAddress") or item.get("mac") or "").lower() or None,
                "name": item.get("name") or item.get("hostname"),
                "ip_address": item.get("ipAddress") or item.get("ip"),
                "connected_at": item.get("connectedAt"),
            }
            for item in items
        ]

    def _mac(self, client_id: str) -> str:
        """A client's MAC, from its id here (or its MAC, which is what a blocked one is known by). The Integration API
        can't block: its only client actions are for guests. The command the UniFi app itself uses goes by MAC."""
        if _MAC.fullmatch(client_id):
            return client_id.lower()
        if client_id not in self._macs:
            self.list_clients()
        if client_id not in self._macs:
            raise ValueError("UniFi can't see that device now, so it can't be told apart. Look for it with unifi_list_clients again.")
        return self._macs[client_id]

    def block_client(self, client_id: str) -> dict:
        """Disconnects a client and keeps it off until unblocked."""
        return {**self.set_blocked(self._mac(client_id), True), "client_id": client_id}

    def unblock_client(self, client_id: str) -> dict:
        return {**self.set_blocked(self._mac(client_id), False), "client_id": client_id}

    def reconnect_client(self, client_id: str) -> dict:
        """Drops a client so it joins again, for a flaky connection. It's never left unable to."""
        mac = self._mac(client_id)
        self._command("kick-sta", mac)
        return {"reconnected": True, "client_id": client_id, "mac": mac}

    def blocked_clients(self) -> list[dict]:
        """The devices kept off the network. They aren't connected, so list_clients() never has them."""
        response = self._client.get(f"/proxy/network/api/s/{self._site}/rest/user")
        response.raise_for_status()
        return [
            {"id": c["mac"].lower(), "mac": c["mac"].lower(), "name": c.get("name") or c.get("hostname"), "vendor": c.get("oui"), "blocked": True}
            for c in self._unwrap(response.json())
            if c.get("blocked") and c.get("mac")
        ]

    def _command(self, cmd: str, mac: str) -> None:
        response = self._client.post(f"/proxy/network/api/s/{self._site}/cmd/stamgr", json={"cmd": cmd, "mac": mac.lower()})
        if response.status_code in (401, 403):
            raise RenameRefused("UniFi won't let SirisAI do that: the admin its API key belongs to can only view the network.")
        response.raise_for_status()

    def restart_device(self, device_id: str) -> dict:
        """Reboots a UniFi device -- {"action": "RESTART"} to the
        device-scoped action endpoint (POST .../devices/{id}/actions),
        the same action-endpoint shape as the client actions above. See
        this module's docstring for why this is the highest-consequence
        write here."""
        site_id = self._resolve_site_id()
        response = self._client.post(
            f"/proxy/network/integration/v1/sites/{site_id}/devices/{device_id}/actions",
            json={"action": "RESTART"},
        )
        response.raise_for_status()
        return {"restarted": True, "device_id": device_id}

    def ips_events(self, hours: int = 24) -> list[dict]:
        """Intrusion alerts, from the classic API; Network 11 took that away, and has them in its system log."""
        end = int(time.time() * 1000)
        start = end - hours * 3600 * 1000
        response = self._client.post(f"/proxy/network/api/s/{self._site}/stat/ips/event", json={"start": start, "end": end, "_limit": 200})
        if response.status_code in (400, 404):
            return self._threats(start, end)
        response.raise_for_status()
        return [
            {
                "time": e.get("datetime") or e.get("timestamp"),
                "signature": e.get("inner_alert_signature") or e.get("msg"),
                "category": e.get("inner_alert_category") or e.get("catname"),
                "source": e.get("src_ip"),
                "destination": e.get("dest_ip"),
                "action": e.get("inner_alert_action"),
            }
            for e in self._unwrap(response.json())
        ]

    def _threats(self, start: int, end: int) -> list[dict]:
        response = self._client.post(
            f"/proxy/network/v2/api/site/{self._site}/system-log/threat-alert",
            json={"pageNumber": 0, "pageSize": 200, "timestampFrom": start, "timestampTo": end, "threatTypes": ["HONEYPOT", "THREAT"]},
        )
        response.raise_for_status()

        def filled(e: dict) -> str | None:
            """The message with its {PLACES} filled in from the parameters."""
            text = e.get("message_raw") or e.get("title_raw") or e.get("message")
            named = {k: str((v or {}).get("name") or (v or {}).get("id") or "") for k, v in (e.get("parameters") or {}).items() if isinstance(v, dict)}
            return re.sub(r"\{(\w+)\}", lambda m: named.get(m.group(1)) or m.group(1).replace("_", " ").lower(), str(text)) if text else None

        return [
            {
                "time": datetime.fromtimestamp(e["timestamp"] / 1000, UTC).isoformat() if isinstance(e.get("timestamp"), (int, float)) else None,
                "signature": filled(e),
                "category": str(e.get("key") or e.get("category") or "threat").replace("_", " ").lower(),
                "source": None,
                "destination": None,
                "action": None,
            }
            for e in self._unwrap(response.json())
        ]

    def set_blocked(self, mac: str, blocked: bool) -> dict:
        """Block or unblock a client by MAC through the classic stamgr command
        (SirisOS 5.3's network alerts). Unlike the Integration API's actions,
        it works for a client that isn't connected right now, so a device
        blocked earlier can be let back in."""
        self._command("block-sta" if blocked else "unblock-sta", mac)
        return {"mac": mac.lower(), "blocked": blocked}

    def rename_client(self, mac: str, name: str) -> dict:
        """Set a client's name in UniFi, as its own app does: find its record by
        MAC (stat/user, which also has clients that have left), then PUT the
        name on it (rest/user). UniFi can answer ok without having changed
        anything (a key whose admin can only view), so the name is read back."""
        mac = mac.lower()
        base = f"/proxy/network/api/s/{self._site}"

        def record() -> dict | None:
            response = self._client.get(f"{base}/stat/user/{mac}")
            if response.status_code == 400:  # api.err.UnknownUser
                return None
            response.raise_for_status()
            return next(iter(self._unwrap(response.json())), None)

        found = record()
        if not found or not found.get("_id"):
            raise RenameRefused("UniFi doesn't know that device. It may have been forgotten there; try again when it's back on the network.")
        response = self._client.put(f"{base}/rest/user/{found['_id']}", json={"_id": found["_id"], "name": name})
        if response.status_code in (401, 403):
            raise RenameRefused("UniFi won't let SirisAI rename devices: the admin its API key belongs to can only view the network.")
        if response.status_code == 400:
            raise RenameRefused(f"UniFi didn't accept the name '{name}'.")
        response.raise_for_status()
        if (record() or {}).get("name") != name:
            raise RenameRefused("UniFi said yes but the name didn't change. Check that the admin its API key belongs to can edit the network.")
        return {"mac": mac, "name": name}

    def traffic(self) -> dict:
        """Live traffic for SirisOS's house view (2.76): the gateway's WAN
        rates, each UniFi device (gateway, switches, access points) and each
        client, in bytes per second, with what each connects through. Uses
        the classic stat endpoints (stat/health, stat/device, stat/sta),
        which carry the rates; the Integration API lists don't."""
        base = f"/proxy/network/api/s/{self._site}"

        def get(path: str) -> list[dict]:
            response = self._client.get(base + path)
            response.raise_for_status()
            return self._unwrap(response.json())

        rate = lambda item, key: float(item.get(key) or 0)  # noqa: E731
        kinds = {"ugw": "gateway", "udm": "gateway", "uxg": "gateway", "usw": "switch", "uap": "access_point"}
        raw_devices = get("/stat/device")
        gateway = next((d for d in raw_devices if kinds.get(str(d.get("type"))) == "gateway"), {})

        # WAN: the gateway's own wan1/wan2 records hold a steady rate. stat/health's "wan"
        # subsystem (and the gateway's `uplink`) read 0 between the controller's refreshes on a
        # Cloud Gateway Ultra, so they're only the fallback, e.g. for older gateways.
        health_wan = next((h for h in get("/stat/health") if h.get("subsystem") == "wan"), {})
        links = [w for w in (gateway.get("wan1"), gateway.get("wan2"))
                 if isinstance(w, dict) and ("rx_bytes-r" in w or "tx_bytes-r" in w)]
        if links:
            wan_rx, wan_tx = sum(rate(w, "rx_bytes-r") for w in links), sum(rate(w, "tx_bytes-r") for w in links)
        else:
            wan_rx, wan_tx = rate(health_wan, "rx_bytes-r"), rate(health_wan, "tx_bytes-r")

        devices = [{
            "mac": d.get("mac"), "name": d.get("name") or d.get("model"), "model": d.get("model"),
            "type": kinds.get(str(d.get("type")), str(d.get("type") or "")),
            "state": "online" if d.get("state") == 1 else "offline",
            "uplink_mac": (d.get("uplink") or {}).get("uplink_mac"),
            "rx_bps": rate(d, "rx_bytes-r"), "tx_bps": rate(d, "tx_bytes-r"),
        } for d in raw_devices]
        clients = [{
            "mac": c.get("mac"), "name": c.get("name") or c.get("hostname") or c.get("oui") or c.get("mac"),
            "ip": c.get("ip"), "wired": bool(c.get("is_wired")),
            "named": bool(c.get("name")), "first_seen": c.get("first_seen"),
            "uplink_mac": c.get("sw_mac") if c.get("is_wired") else c.get("ap_mac"),
            "rx_bps": rate(c, "wired-rx_bytes-r" if c.get("is_wired") else "rx_bytes-r"),
            "tx_bps": rate(c, "wired-tx_bytes-r" if c.get("is_wired") else "tx_bytes-r"),
        } for c in get("/stat/sta")]
        self._fill_device_rates(devices, clients, (wan_rx, wan_tx))
        return {"wan": {"rx_bps": wan_rx, "tx_bps": wan_tx, "isp": health_wan.get("isp_name")},
                "devices": devices, "clients": clients}

    def client_details(self) -> list[dict]:
        """Who's connected, with what the new-device watch needs (app/homelab/
        devices.py): MAC, the name set in UniFi, hostname, the maker from the
        MAC's OUI, and which network or Wi-Fi it's on. Classic stat/sta, like
        traffic()."""
        response = self._client.get(f"/proxy/network/api/s/{self._site}/stat/sta")
        response.raise_for_status()
        return [
            {
                "mac": (c.get("mac") or "").lower(),
                "name": c.get("name"),
                "hostname": c.get("hostname"),
                "vendor": c.get("oui"),
                "network": c.get("network") or c.get("essid") or ("wired" if c.get("is_wired") else None),
                "ssid": c.get("essid"),
                "ip": c.get("ip"),
                "wired": bool(c.get("is_wired")),
                "first_seen": c.get("first_seen"),
            }
            for c in self._unwrap(response.json())
            if c.get("mac")
        ]

    @staticmethod
    def _fill_device_rates(devices: list[dict], clients: list[dict], wan: tuple[float, float]) -> None:
        """Devices that don't report their own rate (on a Cloud Gateway Ultra, none of them
        do: the figures are spread over port tables) get the traffic flowing through them,
        which is what a link in the house view carries: the gateway gets the WAN rate, and a
        switch or access point gets the sum of its clients and of the devices below it."""
        by_mac = {d["mac"]: d for d in devices if d.get("mac")}
        below: dict[str, list[dict]] = {}
        for item in [*devices, *clients]:
            if item.get("uplink_mac") in by_mac and item.get("uplink_mac") != item.get("mac"):
                below.setdefault(item["uplink_mac"], []).append(item)
        done: dict[str, tuple[float, float]] = {}

        def through(device: dict, seen: frozenset[str]) -> tuple[float, float]:
            mac = device["mac"]
            if mac in done:
                return done[mac]
            if device["rx_bps"] or device["tx_bps"]:
                rates = (device["rx_bps"], device["tx_bps"])
            elif device["type"] == "gateway":
                rates = wan
            else:
                rx = tx = 0.0
                for item in below.get(mac, []):
                    if item.get("mac") in by_mac:
                        if item["mac"] in seen:   # a loop in reported uplinks: count it once
                            continue
                        item_rx, item_tx = through(item, seen | {mac})
                    else:
                        item_rx, item_tx = item["rx_bps"], item["tx_bps"]
                    rx, tx = rx + item_rx, tx + item_tx
                rates = (rx, tx)
            done[mac] = rates
            return rates

        for device in by_mac.values():
            device["rx_bps"], device["tx_bps"] = through(device, frozenset({device["mac"]}))

    @staticmethod
    def _unwrap(data: object) -> list[dict]:
        """The Integration API wraps list responses as {"data": [...]}."""
        if isinstance(data, dict):
            return data.get("data") or []
        return data if isinstance(data, list) else []

    def close(self) -> None:
        self._client.close()
