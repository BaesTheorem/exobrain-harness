# otcap

`otcap` reads OpenTable availability from a capture that your own browser made.

## What it is

`otcap` is a local command. A person uses opentable.com, or the booking page on a restaurant's website, in Chrome with DevTools open. That person then saves the network log as a HAR file. `otcap` reads the file and prints each open time slot that the OpenTable server sent to the browser.

The tool answers one question from a restaurant: does the booking page show all the tables that the system offers? The capture is the evidence.

- If the server sent a slot and the page did not show it, the fault is in the page.
- If the server did not send the slot, the cause is in the restaurant's availability settings. A person with access to those settings must examine them.

## What it does not do

- It makes no network request. OpenTable's robots.txt closes its availability and booking addresses to automated clients (read on 2026-12-29). Thus the tool uses only the traffic that your browser received while you used the site.
- It does not make a reservation. `otcap link` prints the address of OpenTable's own booking page for one slot. You open that page and you confirm the reservation there.

## Use

1. Open the restaurant's page on opentable.com, or the booking page on the restaurant's website.
2. Open DevTools (Option+Command+I) and select the Network tab. Keep it open.
3. Set the party size, the date and a time, then search. Do this again for each time or party size that you want to compare.
4. At the top of the Network panel, select "Export HAR (sanitized)". Save the file.
5. Run `opentable/bin/otcap slots ~/Downloads/www.opentable.com.har`.

You can also right-click a request, select Copy, then "Copy all as HAR (sanitized)", and run `pbpaste | opentable/bin/otcap slots -`.

`otcap howto` prints these steps.

## Commands

| Command | Result |
| --- | --- |
| `otcap slots CAPTURE` | Each open slot that the server sent, for each date and party size in the capture |
| `otcap slots CAPTURE --from 5pm --to 9pm --party 1` | The same list with filters |
| `otcap diff CAPTURE --shown "6:30 PM, 6:45 PM"` | The slots that the server sent and the page did not show |
| `otcap link CAPTURE --at 6:30pm` | The address of OpenTable's booking page for that slot (`--open` opens it in your browser) |
| `otcap report CAPTURE --shown "..." -o report.md` | A Markdown summary with no tokens, which you can send to the restaurant |
| `otcap requests CAPTURE` | Each OpenTable data request in the capture, with a mark on those that the tool read |
| `otcap howto` | The capture steps |

`CAPTURE` can be `-` to read one pasted response from stdin. A pasted response has no request, so give `--date`, `--time` (the time that you searched for) and `--party`.

## Limits

- The response format comes from two open-source projects, which the module docstring names. It does not come from a capture made for this tool, and the tests use made-up captures in that format. Your first capture is the first test with live data.
- `otcap requests` is the check for a format that the tool does not know. A request that holds time slots and has the mark `no` is such a format.
- A slot token becomes stale in a short time. Make a new capture before you use `otcap link`.
- The `seating` value in the booking link is the seating label of the slot. The source project confirmed this for `default` only.
- A closed slot arrives with no time. The tool can count closed slots, but it cannot give their times.

## Privacy

- Chrome's sanitized export has no `Cookie`, `Set-Cookie` or `Authorization` header. The answers in it still hold slot tokens. An export with sensitive data also holds your session cookies, and `otcap` prints a warning for such a capture.
- Keep captures in `opentable/captures/`, which is not in the git repository, or delete them after use.
- `otcap report` and `otcap slots --json` contain no cookie, token or slot hash.

## Tests

`pytest tests/test_otcap.py`. One test reads the module's imports and fails if a network library appears.
