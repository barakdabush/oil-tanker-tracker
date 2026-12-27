# Rules for every pull request

## Why we exist

Our customers make decisions about the oil market. They come to us for insight they cannot see in raw ship
data: where the oil is, where it is going, and what is unusual. That only has value if it is **true**.
A wrong number is worse than no number: it costs a customer money, and it costs us their trust.

This page is about what we promise. How we build it (code style, folders, migrations, tests) is in
[`.agentrules`](.agentrules).

When two goals conflict, this order decides: **correct → honest about doubt → useful → fast → pretty**.

## 1. Data and calculations are true

1. **Real data only.** Never show made-up, sample or filled-in values as real ones.
2. **Unknown is unknown.** Missing data is not 0, not "stopped" and not "empty". Show "Unknown" or leave it out.
3. **Say where a number comes from.** Keep the source next to the value. Say "estimate" when we estimate, with a range
   when we can.
4. **One ship counts once.** Match ships by IMO or MMSI number, never by name alone. Follow a ship when its MMSI changes.
5. **Check against physics.** Refuse what cannot be true: 102 knots, a cargo the hull cannot carry, a jump across land.
6. **Do not call silence a fact.** Say whether a ship is dark or just outside our coverage. A port we could not hear
   had no data that day, not no ships.
7. **One calculation, one place.** The same number must be the same on every screen. Use the shared function.
   A changed rule reaches every screen, alert, forecast and stored day in the same release, or the pull request names what is left.
8. **Units and time are explicit.** Store and compare in UTC. Show the unit. Do not compare a part of a day with a
   full one.
9. **No looking ahead.** A forecast, and its test, may use only what was known at that moment. Compare it with a
   simple guess, and show its real hit rate.

## 2. Prove it before you merge

1. **Measure on real data.** For a changed calculation, give the number before and after, and on how many ships.
2. **Check against something independent**, such as a register, port calls or an official figure. If there is
   nothing to check against, say "not proven".
3. **Fix the cause**, then repair the wrong data that is already stored.
4. **Every bug fix has a test** that fails without the fix. Tests that need no database go in `backend/tests/ais`,
   the only backend tests CI runs.
   For a broken or changed call, the test goes through the caller (such as the endpoint), not only the function.
5. **Bad data that can come back gets a data check** (`docs/data-checks.md`).
6. **Say what you did not test.** Never hide a failing test, and never switch one off to get green.

## 3. Customers can trust what they see

1. **Lead with the insight.** Every chart answers a question. Show the conclusion in the graph itself, the detail after it.
2. **Plain, short words.** Explain a term the first time it appears.
3. **Mark a change of method.** When a new calculation makes a chart jump, mark the day, so nobody reads it as news
   from the market.
4. **An accusation needs strong evidence.** For sanctions, dark ships and ship-to-ship transfers, say "possibly" unless
   the ship is identified for certain, and show why.
5. **Fail honestly.** If a source is down, show how old the data is. Never show an empty chart as if it meant zero.
6. **It works on a phone** (375 px wide).

## 4. Production stays safe

Merging to `main` deploys to the live site at once.

1. **One purpose per pull request**, small enough to review.
2. **The server is small** (under 4 GB of memory). Read `vessel_positions` with a time limit, work in small steps, and
   say what heavy jobs cost.
3. **Migrations** keep a single head, work up and down, and are tried on a real PostgreSQL. Say so if one deletes or
   rewrites data.
4. **Respect the sources:** their limits, licences and terms. Do not waste quota.
5. **No secrets or personal data** in code, logs or pull requests. Anything that changes data needs the admin token.
6. **Look after the deploy.** Check the live site and the first run of new jobs.

## 5. Every pull request

- Says in plain words **what changes for the customer, and why**.
- Fills in the checklist, and explains any rule it does not follow.
- Adds **one line** to `CHANGELOG.md`: at most 15 words, the purpose and not the code.
- Updates the page in `docs/` when a method changes.

## Adding a rule

When a mistake teaches us something, add the rule in the pull request that fixes it. Keep it to one or two
sentences. Remove or merge rules that no longer help: a list nobody reads protects nobody.
