kind: feature

- **SirisAI asks for a server's sudo password when it needs one**, instead of stopping at "needs passwordless sudo". Restarting a service, installing updates, restarting or shutting down a server, one `sudo` command in chat, and changing a job in a system cron file all do it. A server with a passwordless rule still never asks.
- The password is used once and never kept. It isn't in the audit log, the chat, the attention feed or anything the model reads, and it reaches the server on ssh's stdin, not in a command. Five wrong ones stop it for 10 minutes. It comes after the approval PIN, not instead of it.
- **`ssh_restart_service`**: "restart nginx on the NAS" has its own tool, and the feed's Restart button uses it. It needs the PIN and is never approved by voice.
- `GET /siris/servers/{name}/controls`: the services that can be restarted, failed ones first, and a restart or shutdown that's waiting.
- A server that can't be reached says which and why from `/siris/tools/{name}/run`, not just "failed".

## Milestone

**Done** -- A server's sudo password, asked for when it's needed (NEXT_VERSION). Passwordless sudo is tried first; without it a call answers `403 sudo_required: <server> needs <user>'s password to <what>.` (a second line has the sudoers rule that would stop it asking), and the client sends the same request again with `sudo_password` (`/siris/tools/{name}/run`, `/siris/chat/confirm` and its stream, the feed's `act`, `/siris/cron_jobs/edit`). `sudo_rejected` is a wrong one, `sudo_locked` too many. `app/ssh/sudo.py` holds it in a ContextVar for the one request and one server, and runs the command as root with `sudo -S`, the command's own stdin being /dev/null. Nothing autonomous can use it: a scheduled reboot still needs the rule. Verified in `tests/test_sudo_password.py` with a stand-in sudo behind a real shell and a password full of shell characters: it isn't on any command line, in the log, the audit log, the conversation or the changed file.
