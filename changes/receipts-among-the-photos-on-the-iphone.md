kind: feature

- Receipts among the photos on the iPhone. SirisOS sends the photos that read like a receipt each night, and SirisAI keeps one only when it's plainly a receipt for something already paid for, with the shop, the date and the total all read from it.
- The total has to be a figure that's really printed on it, and the date has to make sense for when the photo was taken. Anything else isn't kept, and SirisAI says why.
- The same photo sent twice is kept once. A photo of a purchase that already has a receipt, say from email, is kept as that one's duplicate.

## Milestone

**Done** -- Receipts among the photos on the iPhone (NEXT_VERSION). `POST /siris/documents/receipts/photo` (`app/things/from_photo.py`) is stricter than a receipt added by hand, because SirisOS offers the photo for deletion once it's filed: nothing is kept unless the shop, date and total were all read, the total is printed in the text, and the date is within 60 days before the photo. Photos are remembered by their contents, a second receipt of one purchase is set aside through `receipt_dupes`, and a model that doesn't answer gives 503, so SirisOS tries again. Verified with `tests/test_photo_receipts.py`. Not tried on real photos.
