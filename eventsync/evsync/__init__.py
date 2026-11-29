"""eventsync: publish the Kansas City Rationality and EA events from Luma onto the mirrors.

Luma is where the events are written. Meetup, LessWrong, the EA Forum and the Facebook Page
are mirrors. One run reads the public Luma calendar, compares each mirror with it, and brings
the mirror to what Luma says. Run ``eventsync plan`` to see the difference without a write.

INVARIANTS (each module adds its own):
- Luma is the only source. Nothing here writes to Luma or reads its login cookie.
- A mirror is tied to its Luma event in the ledger by the Luma api_id. Before any create, the
  run looks on the platform for the event's Luma link, then for the same title and start
  instant, and adopts what it finds. It never makes a second mirror of one event.
- A cancel needs Luma's own "event-deleted" answer for that api_id. An event that is only
  absent from the feed is reported and left alone.
- A venue that is not in venues.json holds the event. A private address never gets an entry
  there, because this repo is public.
"""
