# Design system

The paper is a fixed-layout PDF whose page is **1236 × 1648 CSS px**, the Kindle Paperwhite's real screen size (300 ppi).
Every number in `build_pdf.py`'s CSS is a screen pixel, so a design made at that size maps one to one. Grayscale only.

**Fonts:** UnifrakturCook (masthead), Playfair Display (headlines), Source Serif 4 (text). All SIL OFL, downloaded on first build.

## Type scale (px)

| Use | Size | Style |
|---|---|---|
| Cover headline, page titles | 84 | Playfair 900 (titles italic) |
| Lead headline | 60 | Playfair 900 |
| Feature headline, section heading | 44 | Playfair 900 / 700 |
| Item headline | 36 | Playfair 700 |
| Body, summaries | 34 (cover 36, briefing 40) | Source Serif 4 |
| Labels, captions, footer | 28–30 | Source Serif 4, bold caps for labels |

**Nothing is smaller than 28px.** E-ink at this density gets hard to read below that.

## Rules and labels

- Page header rule 5px black · section rule 4px black · card top rule 3–4px black · item separator 2px gray `#999`.
- A **black chip** marks a lead story only. Other items use a gray 28px caps source label.
- Gray panel `#efefef`: weather strip, word of the day, rupiah.
- Footer on every page: `← previous` (boxed) · `n / N` · `next →` (boxed). The cover shows the printer's note (quiet gray italic,
  boxed and bold only when a source was out of date) instead of the previous button.

## Spacing

20px after the page header · 28px between sections · item padding 12–14px · grid gap 36px · page margins 51 / 66 / 60 (top / sides / bottom).

## Pages

1 Front · 2 Today in 60 seconds + Inside · then the sections that have content (The World, Nusantara, The Wire, The Markets,
Substack, Comics, The Almanac, optional The Day Ahead) · then one page per full story (the lead stories, free Substack posts).

A page holds about 190 words of story text at this size, so a "full story" page is the opening of the article plus a QR code for the rest.

## Fitting and filling

Every edition has different amounts of content, so `layout.js` adjusts each page after layout: **trim** (shorten `.trim` excerpts a little at a time),
**fit** (drop `.fit` items), **fill** (story pages run to the last line, the last paragraph cut at a sentence) and **grow** (spare height goes to photos, then
into section and row spacing), so pages end flush with the footer. A lead without a photo shows its summary set large instead. The cover is excluded:
its photo stretches by CSS. `tests/layout_qa.py` checks this on 13 scenarios.

### Details of fit

Optional items carry the class `fit`. After layout, a page that is too tall drops its last `fit` item, taking it from the group with
the most items so columns shrink evenly. `[fit] page N: dropped K item(s)` is logged; `[OVERFLOW]` means even that was not enough.
