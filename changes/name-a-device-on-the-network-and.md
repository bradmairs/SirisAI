kind: feature

- **Name it on a new device's card names it in UniFi.** It used to take the device's hostname or maker, tell only SirisAI, and close.
- The card closes only once UniFi has the name, read back to be sure. If UniFi refuses, the card stays and says why. With no name it asks for one.
- New: `POST /siris/hub/v1/network/{mac}/name`, so SirisOS's Network watch can name any device, including ones that were given a stand-in name before.
- Naming a device from chat reaches UniFi too.
- UniFi's API key needs an admin who can edit the network, the same as for blocking a device.

## Milestone

Naming a device on the network reaches UniFi. The new-device card, SirisOS's Network watch and `network_name_device` all go
through `UniFiClient.rename_client` (`stat/user/{mac}`, then `PUT rest/user/{id}`, then the name read back), and nothing is
kept in SirisAI unless UniFi took it. Verified with tests against a stand-in UniFi: a name taken, a key that can only view, a
name refused, a change UniFi said yes to but didn't make, a device it doesn't know, and UniFi not answering. Not tried on a
real UniFi console before release.
