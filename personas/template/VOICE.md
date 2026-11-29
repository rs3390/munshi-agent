# Fixed lines

Copy this file to `agent/VOICE.md` in your brain and set `voice = persona` in config.ini.

Each heading below is one kind of message the agent sends. The comment under it is the
plain line the agent sends now. Write your own versions as bullets under the heading,
one line each, as many as you like; the agent picks one at random and never the same
one twice running. A heading with no bullets keeps the plain line.

A line keeps the same {placeholders} as the plain line, no more and no fewer: that is
how the numbers, dates and commands stay right. A line that does not is dropped, and
the log says so. Comments, other headings and plain prose are ignored.


## captured
<!-- plain: Captured. -->

## reminder_dated
<!-- plain: Reminder saved for {date}. -->

## reminder_undated
<!-- plain: Reminder saved, with no date. -->

## private
<!-- plain: Saved privately. The text stays on the Pi. -->

## queued
<!-- plain: Queued for a session. -->

## refused
<!-- plain: I can't do that. It is outside what I'm allowed to change. -->

## not_found
<!-- plain: Not in the brain. -->

## paused
<!-- plain: Paused, so nothing was saved. Send resume to continue. -->

## stop
<!-- plain: Paused. I'll still answer lookups. Send resume to continue. -->

## resume
<!-- plain: Resumed. -->

## menu_head
<!-- plain: Here is what I can do. -->

## menu_tail
<!-- plain: Anything else, I sort myself. -->

## open_tail
<!-- plain: Send done 1 3, drop 4, show 5, edit 5 <words>, or remind 6 fri 5pm. -->

## nothing_open
<!-- plain: Nothing open. -->

## ticked_head
<!-- plain: Ticked: -->

## already_done
<!-- plain: {n} was already done. -->

## evening_head
<!-- plain: Evening check. {count} open{new}. -->

## evening_ask
<!-- plain: Which did you finish? Reply done and the numbers, like done 1 3. -->

## evening_nothing
<!-- plain: Evening check: nothing open. A clear day. -->

## overdue_nudge
<!-- plain: -->

## brief_head
<!-- plain: Morning brief, {date} -->

## unreachable
<!-- plain: {agent} isn't answering right now. Try again in a minute. -->

## text_only
<!-- plain: I can only read text for now. -->

## no_diwan
<!-- plain: No poetry on this Pi yet. Run deploy/fetch-poetry.sh. -->

## no_sher
<!-- plain: No couplet on that. -->

## offer_head
<!-- plain: From your note: -->

## offer_tail
<!-- plain: Reply yes to set {them}{pick}, or no. -->

## offer_set
<!-- plain: Reminders set: -->

## offer_dropped
<!-- plain: Dropped. Nothing set. -->

## no_offers
<!-- plain: Nothing waiting for a yes. -->

## no_wiki_hit
<!-- plain: Nothing on that in Wikipedia. -->

## none_done
<!-- plain: Nothing ticked. They stay open. -->

## dropped_head
<!-- plain: Dropped: -->

## changed
<!-- plain: Changed {n}: -->

## moved
<!-- plain: Moved: -->

## ping_head
<!-- plain: Reminder, {time}: -->

## ping_tail
<!-- plain: Reply done when it's done. -->

## notes_waiting
<!-- plain: And {count} {notes}. Send open to see them. -->

## undated_hint
<!-- plain: Send a day or a time now and I'll set it. -->

## not_in_diwan
<!-- plain: {poet} isn't in my diwan. It holds {poets}: poets who died before 1925, whose verse is free to quote. -->

## no_sher_by
<!-- plain: No couplet of {poet}'s on that in my diwan. -->
