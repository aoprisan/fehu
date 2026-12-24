# What to build next: research

Read on 2026-12-23 for the economy API and the three servers that speak it: this one,
[bifrost](https://github.com/aoprisan/bifrost)'s and [galdr](https://github.com/aoprisan/galdr)'s
`examples/economy`. `missing-features-analysis.md` weighs gaps found in our own plan and code; this
looks outside, at specifications, other products and studies. Each entry gives the best case for a
feature, what speaks against it, and a verdict.

Sources marked *(summary)* were read as a search engine's summary, not in full.

| | Feature | Verdict |
|---|---|---|
| 1 | Agents: MCP 2026-07-28 | **Built** in bifrost, and so in galdr |
| 2 | Work at a time inside the server | **Built** in bifrost and galdr |
| 3 | A daily row of what came in and went out | Next; small |
| 4 | Bought and earned currency in separate wallets | Decide before any real money |
| 5 | Holds: reserve now, take or release later | When something waits on somebody else |
| 6 | Purchase limits per player | When a catalogue item needs one |
| 7 | Refunds from app stores | Only with real money; as a debt, not a negative wallet |
| 8 | Rate-limit headers | When the draft is an RFC |
| 9 | Paid random rewards | Do not build |

## 1. Agents: MCP 2026-07-28

**For.** The July revision removed the `initialize` handshake, sessions and `ping`; each request
names its version, and a server must answer `server/discover`. A client that speaks only this
revision could not have used our servers. A server may serve both eras on one endpoint, and one
that does works with every kind of client.[^mcp-versions] [^mcp-http]

**Against.** The specification's own table says a client that speaks both falls back to the
handshake, so nobody was locked out yet. Its new headers must be compared with the body, which is
one more way to refuse a call.

**Verdict: built**, because it is one file and the old era is untouched. Left out: the tasks
extension. Jobs already have a document to poll, and a second way to follow the same job is worth
building when a client asks for it.

## 2. Work at a time inside the server

**For.** Jobs that finish later need somebody to finish them. A client that polls is somebody who
can be away.

**Against.** A tick is a writer that nobody asked for: it takes the lock and can race a restart.

**Verdict: built.** This server always had its engine step. bifrost and galdr now have scheduled
ops: one call per interval at most, also across a restart, and nothing stored when nothing changed.

## 3. A daily row of what came in and went out

**For.** The money supply and prices move together in a game too. Two studies had EverQuest II's
records: one saw a server's prices rise by more than 50% in five months while new players
arrived;[^eq2-news] another, on 314 million transactions in four months, found that prices moved
with the money supply.[^eq2-review] EVE Online's operator publishes sinks and faucets every month,
with the history as a file.[^eve]

**Against.** Both studies are of one game, and observational, and they do not agree on why: the first
links rising prices to new players, the second found that more players went with *lower* prices.
Neither says what a sink would have done. A chart is no policy either, and this server's flow meter
leaves history out on purpose, because whoever reads it can keep it.

**What holds.** The case for *recording* does not need the causal claim. An operator who sees
prices rise asks since when, and only a record made at the time can answer.

**Verdict: next.** One row per day and reason, written by the engine step here and by a scheduled
op in the other two. The dashboard already has the reading; it lacks yesterday.

## 4. Bought and earned currency in separate wallets

**For.** The EU's consumer authorities say that currency bought with money should show its price in
money, without being split into several currencies that hide the cost. Currency that can only be earned is not
covered.[^eu] A wallet that mixes both cannot say which rules a coin falls under, and coins cannot be
sorted out afterwards. A Digital Fairness Act was announced for late 2026 and may turn some of this
into law.[^dfa]

**Against.** The principles are guidance and not law, and several currencies in one game is
itself something they warn about. Nothing here takes real money, and `Multi-currency` is rated very
low in our own analysis, for good reasons.

**What holds.** Both. Two *kinds* of wallet in one currency (a tag on where a cent came from) keep the
ledger as it is and still answer the question.

**Verdict: decide before the first real payment, build nothing now.**

## 5. Holds: reserve now, take or release later

**For.** TigerBeetle makes this a primitive: a pending transfer reserves an amount, a second one
posts it (up to that amount) or voids it, and a timeout returns the money by itself.[^tb] Auctions,
trades between players and any payment that waits for an outside service need it. This server
already reserves cash for resting orders.

**Against.** Inside one server a purchase is one transaction and has nothing to wait for. A hold adds
a state to every wallet (`balance`, `reserved`), a way to forget money there, and a race between
taking and expiring. The answers already carry `reserved_cents` and `available_cents`, so clients
will not break when it comes.

**Verdict: with the first feature that waits on somebody else**, most likely an auction. The
timeout is then a scheduled op.

## 6. Purchase limits per player

**For.** Stock limits are not everywhere: PlayFab's second economy API dropped items with a limited
global supply and tells games to count on their own server.[^playfab] We have that
(`available`), and the parity check races 64 buyers for five units. The next request is
usually "one per player".

**Against.** The game's server can refuse a second purchase itself, and it knows more: seasons,
regions, linked accounts. A count per player and item is a row that never goes away.

**Verdict: small, when an item needs it.** An optional `per_player` on the item; the holding's row
can carry the count.

## 7. Refunds from app stores

**For.** A refunded purchase whose coins stay is free money. Google lists voided purchases, only for
the last 30 days, and suggests a negative balance until the player has paid back.[^play]

**Against.** "No wallet below zero" is what makes our supply check simple, and every payment relies on
it. Refund events arrive late and twice.

**What holds.** The need, not the form. Taking back what is there and writing the rest down as a
debt that later income pays first keeps the rule. The store's order id as the idempotency key makes
the second event harmless.

**Verdict: only with real money.** Apple's side has not been read.

## 8. Rate-limit headers

**For.** `RateLimit` and `RateLimit-Policy` tell a client how much it may still send before it is
refused.[^rl]

**Against.** Still a draft (12, November 2026), and its syntax changed between versions. The
`Idempotency-Key` header is also a draft (09, November 2026), but there the behaviour we
have is the one it asks for: a key that comes back with other input is refused.[^idem]

**Verdict: wait for the RFC.**

## 9. Paid random rewards

**For.** They sell.

**Against.** Spending on them goes with problem gambling: r = 0.26 over 15 studies in one
meta-analysis, 0.37 when corrected for unpublished studies;[^garea] r = 0.27 in a
review of 13 publications, 12 of which found the link.[^spicer] The strongest reply is
that all those studies are snapshots: gamblers may simply buy more of them, and the correlation is
small to moderate. That limits what can be said about the *cause*. It does not help the case for
building it, since either way the feature earns more from people with a gambling problem.

**Verdict: do not build.** Random *drops* for playing are another matter, and need a seeded draw in
the journal, not a payment.

## Limits of this reading

- A short search, in English. No player or operator was asked.
- The EverQuest II studies and both reviews of loot boxes were not read in full.
- Whether the Digital Fairness Act has been proposed by now could not be confirmed.

[^mcp-versions]: Model Context Protocol, [Versioning, 2026-07-28](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/docs/specification/2026-07-28/basic/versioning.mdx), with the table of old and new clients and servers.
[^mcp-http]: Model Context Protocol, [Streamable HTTP, 2026-07-28](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/docs/specification/2026-07-28/basic/transports/streamable-http.mdx).
[^eq2-news]: IEEE Spectrum, [Virtual economies and the real things](https://spectrum.ieee.org/virtual-economies-and-the-real-things), and USC Annenberg, [How would a massive multiplayer game respond to an economic collapse?](https://annenberg.usc.edu/node/18646), on a paper in *New Media & Society*, August 2009 *(summary)*.
[^eq2-review]: Game Developer, [Economic research on MMORPGs, a very quick overview](https://www.gamedeveloper.com/business/economic-research-on-mmorpgs-a-very-quick-overview) *(summary)*.
[^eve]: CCP Games, [Monthly Economic Report, February 2021](https://forums.eveonline.com/t/monthly-economic-report-february-2021/302188) *(summary)*.
[^eu]: Consumer Protection Cooperation Network, [Key principles on in-game virtual currencies](https://commission.europa.eu/document/download/8af13e88-6540-436c-b137-9853e7fe866a_en?filename=Key+principles+on+in-game+virtual+currencies.pdf), March 2025 *(summary)*.
[^dfa]: Liaise Advocaten, [What the proposed Digital Fairness Act means for loot boxes and virtual currency](https://www.liaiseadvocaten.nl/en/digital-fairness-act-video-games/) *(summary)*.
[^tb]: TigerBeetle, [Two-phase transfers](https://docs.tigerbeetle.com/coding/two-phase-transfers/) *(summary)*.
[^playfab]: Microsoft, [PlayFab Economy v2 FAQ](https://learn.microsoft.com/nb-no/gaming/playfab/features/economy-v2/faq) *(summary)*.
[^play]: Google, [Voided Purchases API](https://developers.google.com/android-publisher/voided-purchases) and [Fight fraud and abuse](https://developer.android.com/google/play/billing/security) *(summary)*.
[^rl]: IETF, [RateLimit header fields for HTTP, draft 12](https://datatracker.ietf.org/doc/draft-ietf-httpapi-ratelimit-headers/12/) *(summary)*.
[^idem]: IETF, [The Idempotency-Key HTTP Header Field, draft 09](https://www.ietf.org/archive/id/draft-ietf-httpapi-idempotency-key-header-09.html) *(summary)*.
[^garea]: Garea et al., [Meta-analysis of the relationship between problem gambling, excessive gaming and loot box spending](https://figshare.utas.edu.au/articles/journal_contribution/Meta-analysis_of_the_relationship_between_problem_gambling_excessive_gaming_and_loot_box_spending/22996898) (open copy) *(summary)*.
[^spicer]: Spicer et al., [Loot boxes, problem gambling and problem video gaming: a systematic review and meta-synthesis](https://pearl.plymouth.ac.uk/handle/10026.1/17268) (open copy) *(summary)*.
