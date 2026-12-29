kind: fix
- **Receipts whose summary has no price now say what they came to**, read from the receipt itself. Only a dollar figure the receipt labels as its total counts. When its figures disagree (say a deposit, or part paid by gift card), it's in another currency, or the email is about a return or refund, there's no figure and it says why. Nothing is guessed.

## Milestone
**Done** -- The total from the receipt itself (NEXT_VERSION). `app/documents/receipt_total.py`; `total`, `total_from` and `no_total` on receipts in `GET /siris/documents` and `/siris/documents/{id}`, which SirisOS shows on its receipt lists. Verified with `tests/test_receipt_total.py`: totals beside and under their label, GST, deposits, gift cards, several totals, other currencies and refunds.
