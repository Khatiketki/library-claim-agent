# Same 10 books, priced for a second country (UK, GBP)

Locale is a setting, not hardcoded: the UK packet is the same sweep re-run from the `price` stage with
`python -m pipeline.run sweeps/<id> --from price --country GB --currency GBP --out claim_packet_GB.json`.
Same lines, same identifications; only the marketplace and currency change (eBay US → eBay UK).

Files: `claim_packet_GB.json`, `report_GB.html` (this folder). The 10 books are the first 10 of the hand-checked price sample.

| ID | Title | US new (USD) | US used (USD) | UK new (GBP) | UK used (GBP) | UK source | UK retrieved |
|---|---|---|---|---|---|---|---|
| B0853 | Cursed Princess Club Volume 2 | 25.68 | 9.99 | 15.05 | 11.58 | [eBay UK](https://www.ebay.co.uk/sch/i.html?_nkw=Cursed+Princess+Club+Volume+2+LambCat&LH_ItemCondition=1000&LH_BIN=1) | 2026-12-11 |
| B1187 | Muse of Nightmares | 19.74 | 8.52 | 12.36 | 7.03 | [eBay UK](https://www.ebay.co.uk/sch/i.html?_nkw=Muse+of+Nightmares+Laini+Taylor&LH_ItemCondition=1000&LH_BIN=1) | 2026-12-11 |
| B0234 | Let me list the ways | 16.73 | 5.23 | 11.96 | 4.59 | [eBay UK](https://www.ebay.co.uk/sch/i.html?_nkw=Let+me+list+the+ways+Sarah+White&LH_ItemCondition=1000&LH_BIN=1) | 2026-12-11 |
| B1292 | Caraval | 15.99 | 6.94 | 12.92 | 5.45 | [eBay UK](https://www.ebay.co.uk/sch/i.html?_nkw=Caraval+Stephanie+Garber&LH_ItemCondition=1000&LH_BIN=1) | 2026-12-11 |
| B0783 | Cheeky Brat, Vol. 1 | 12.35 | — | 11.78 | — | [eBay UK](https://www.ebay.co.uk/sch/i.html?_nkw=Cheeky+Brat%2C+Vol.+1+Miyuki+Mitsubachi&LH_ItemCondition=1000&LH_BIN=1) | 2026-12-11 |
| B0304 | Stateless | 14.61 | 6.83 | 10.30 | 5.08 | [eBay UK](https://www.ebay.co.uk/sch/i.html?_nkw=Stateless+Elizabeth+Wein&LH_ItemCondition=1000&LH_BIN=1) | 2026-12-11 |
| B0531 | City of Fallen Angels | 17.45 | 4.62 | 11.62 | 4.05 | [eBay UK](https://www.ebay.co.uk/sch/i.html?_nkw=City+of+Fallen+Angels+Cassandra+Clare&LH_ItemCondition=1000&LH_BIN=1) | 2026-12-11 |
| B0392 | When the World Tips Over | 17.47 | 6.83 | 12.59 | 5.34 | [eBay UK](https://www.ebay.co.uk/sch/i.html?_nkw=When+the+World+Tips+Over+Jandy+Nelson&LH_ItemCondition=1000&LH_BIN=1) | 2026-12-11 |
| B1133 | A Touch of Blood | 16.72 | 9.80 | 10.81 | 9.99 | [eBay UK](https://www.ebay.co.uk/sch/i.html?_nkw=A+Touch+of+Blood+Sajni+Patel&LH_ItemCondition=1000&LH_BIN=1) | 2026-12-11 |
| B1212 | Broken Throne | 20.11 | 10.07 | 11.00 | 6.77 | [eBay UK](https://www.ebay.co.uk/sch/i.html?_nkw=Broken+Throne+Victoria+Aveyard&LH_ItemCondition=1000&LH_BIN=1) | 2026-12-11 |

All 10 have a UK listing, so none needed currency conversion. Across the whole sweep, 305 confident books are
priced in both countries; 8 of them had no UK listing and use the US price converted at the ECB rate (labelled `converted`).

UK totals: books replacement £10,096.48, used £5,634.98; other contents £714.82-£1,136.83.
Run time 362 s, $0 (eBay API only, no model calls). This packet has no room figures: the depth-model fallback is off by default and the room is not part of the locale check.
