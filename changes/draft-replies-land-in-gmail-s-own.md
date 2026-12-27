kind: fix

- **A draft reply shows up in Gmail's Drafts.** It was saved under a separate label called "Drafts" instead. Any mailbox's own drafts folder is used now, unless you chose another one in settings.
- **It stays in its conversation.** Replies to emails with long message ids, as Outlook's are, lost their link to the thread.
- **"Draft a reply to Sam"** finds Sam's newest email. It failed when the unread emails hadn't been listed first. If several people match, it asks which one.
