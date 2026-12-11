# The look of the news pages: Broadsheet

This file records the look of The Base Rate Times, the public page of the news briefing. Alex picked the look
on 2026-12-11 from three drafts. The style sheet is `news/page/news.css`. The page code is `news/news_page.py`.

## Reference

The front page of the Los Angeles Times (latimes.com), as it rendered on 2026-12-11: white paper, black rules
above the section labels, serif headlines, a regional rail at the right, and one teal accent.

## Type

- Newsreader (serif, variable): the nameplate, the headlines and the text.
- Libre Franklin (sans serif, variable): labels, the dateline, sources and the method note.

The two fonts have the SIL Open Font License. Their files and license texts are in `news/page/fonts/`. The
pages load the fonts from the site, so a browser makes no font request to a different host.

## Palette: five tokens

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| `--paper` | `#FFFFFF` | `#0C0C0D` | the page |
| `--ink` | `#121212` | `#ECECEA` | text, heavy rules, a mark that is set |
| `--soft` | `#595959` | `#A6A6A3` | labels and secondary text |
| `--hair` | `#D6D6D6` | `#303032` | hairline rules |
| `--accent` | `#0B6E6E` | `#5CC6BF` | story numbers, the market figure, the motto, hover and focus |

`--wash` is 5% of ink mixed into paper, for the box of the divergence line. It is not a sixth color.

Contrast ratios (WCAG 2), measured on 2026-12-11. Text needs 4.5 or more.

| Pair | Light | Dark |
| --- | --- | --- |
| ink on paper | 18.73 | 16.53 |
| soft on paper | 7.00 | 8.01 |
| accent on paper | 6.05 | 9.58 |
| ink on wash | 16.88 | 15.15 |
| soft on wash | 6.31 | 7.34 |
| accent on wash | 5.45 | 8.77 |

A hairline rule is decoration (1.45 and 1.48 on paper). No text and no control depends on it.

## Spacing and shape

- Spacing is on a scale of 8 px: 8, 16, 24, 32 and 48 px, and one half step of 4 px (`--s1` to `--s6`).
- There is one border radius: 0.
- No gradients and no shadows, unless this file gives one. It gives none.

## Rules of the look

- The lean of an outlet is a position on five square marks, and a word. It has no color of its own. Red and
  blue are the colors of the two parties in the United States, and some readers cannot tell red from green.
- The framing divergence is three bars, and a word.
- A market figure is large numerals in the accent color.
- On a screen of 1000 px or more, the stories are at the left and the Kansas City rail is at the right.
  The rail moves with the page, then stays at the bottom edge of the window. A script finds a rail that is
  shorter than the window, and that rail stays at the top edge.
- The pages have no photographs, no emoji and no icon set. The site mark and the theme button are the
  only drawings.
- All text shows with scripts off. The theme is the one that the reader set for the site. If the reader
  set none, the theme of the device applies. With scripts off, the page shows no theme button.

## Where the look is

`news/page/news.css` is the source. The publish step copies the sheet and the fonts to the site each time.
Thus the next copy removes a change that a person made on the site. Make each change in this folder. Then
make a local copy of the site with `news-share site`, and examine it before the next edition goes out.

`news/page/mark.svg` is the mark of the site that carries the pages, and the publish step puts it into each
page. Replace that file for a different site.
