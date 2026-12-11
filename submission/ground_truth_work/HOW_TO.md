# Ground truth: what to do at the library (about 1 to 1.5 hours)

Take: phone (charged), a tape measure (or the phone's measure app, e.g. Samsung "Quick Measure" / Google "Measure"),
and these files open on the laptop or phone.

## 1. Books: `books_checklist.csv` (60 books, 20 per wall) — about 40 min

Open `books_checklist.html` on the phone: it shows each book with the photo of its shelf, so you can find it.
For every row in the CSV:

- **CORRECT? (y/n)**: does the app's title match the real book?
- **real_title / real_author**: what the spine/cover really says (copy it exactly).
- **spine_readable (y/n)**: could you read the title from about 30 cm away?
- **height_cm / thickness_cm**: measure the spine for **20** of the books (any 20, mixed sizes).
- **price_new_usd / price_link**: for **15** of the books, look up the price of a new copy (Amazon or Barnes &
  Noble, same edition if you can) and paste the link.

## 2. Book count — about 15 min

The count bar compares the app's total with the real number of books on the shelves you filmed.
Count the books on each wall you filmed (count one shelf row, multiply by the number of similar rows if they are
evenly filled, or count every row for best accuracy). Write the totals here:

- Wall 1 (right, dragon mural): ______ books
- Wall 2 (center, posters): ______ books
- Wall 3 (left, tall shelves and games): ______ books

## 3. Items: `items_checklist.csv` — about 10 min

For each row: is it really in the room (y/n), and how many. Add a row for anything the app missed
(e.g. game boxes, posters, the mural, tables, chairs, rug, sign).

## 4. Room — about 10 min

Measure at floor level, wall to wall:

- Length (right wall to left wall): ______ m
- Width (center wall to the open entrance): ______ m
- Ceiling height: ______ m
- Width of the open entrance: ______ m
- Size of any windows / doors on the three walls: ______

I compute floor area and wall area from these (the open fourth side is excluded and noted).

## Privacy

Don't photograph or write down anything about the people in the room.

When done, save the CSVs and send me the room and count numbers. I turn everything into `eval/ground_truth/`
and run the scoring.
