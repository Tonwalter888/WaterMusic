# Lyrics provider notes

Reviewed on 2026-12-30. Provider APIs and their policies can change; recheck the linked first-party documentation before a release or when changing an integration.

## Integrations used by `lyrics_service.py`

| Provider | Integration | Operational notes | Attribution and rights notes |
| --- | --- | --- | --- |
| Unison | Direct lookup by YouTube video ID, then metadata fallback | Returns TTML, LRC, or plain text. WaterMusic only accepts synchronized results for karaoke display. | The [Unison API guide](https://docs.betterlyrics.org/unison) asks apps to link “Lyrics from Unison” to the song page and link the submitter name to their curator page. Its published eligibility rules include open-source projects under an OSI-approved license that make Unison lyrics free to every user. The lyrics themselves are community submitted; API access is not a blanket lyric license. |
| LiriQo | Aggregated lookup; the authenticated host endpoint can also return the full result list | One request can cover several upstream catalogs. Responses may change as providers and matching rules change. The client sends a WaterMusic User-Agent and stable `X-Client-ID`. | Preserve provider and source details from the response. The [LiriQo Terms](https://github.com/AlFarrizi-Studio/LiriQo/blob/main/TERMS_OF_SERVICE.md) say API access does not grant rights to third-party lyrics and require applicable attribution. The published client-identification policy is scheduled to become mandatory on 2027-01-07; current code already sends both headers. |
| LRCLIB | Exact metadata lookup, then search fallback | WaterMusic sends an identifying User-Agent and caches positive and negative lookups. | [LRCLIB API docs](https://lrclib.net/docs) ask clients to identify themselves and use the service responsibly. Its [Terms](https://lrclib.net/terms) say returned lyrics may be third-party or copyrighted and leave rights compliance to the integrator. |
| BetterLyrics API | Metadata lookup at `api.betterlyrics.org/getLyrics` | The client sends title, artist, album, duration, and video ID. The [current API auth docs](https://docs.betterlyrics.org/docs/authentication) describe cache-first reads: cache misses may need an API key, and keys are not currently being issued to new users. Expect misses for uncached songs. |
| BiniLyrics / Binimum | Short recording-identification lookup, then direct TTML by ISRC when possible; metadata search remains the fallback | A match needs a full title/explicit alias and either a matching artist or duration within three seconds. If the catalog provides a duration, it must also be within three seconds. Valid ISRCs are cached in memory per video, with a short negative-cache window. lrc.red and LyricsPlus receive the resolved ISRC where supported. | The endpoints used here do not expose a clear, standalone content license in their API responses. Do not treat endpoint access as permission to redistribute lyric text. |
| LyricsPlus | Metadata lookup at `lyricsplus.binimum.org` | Supports timed and plain response formats; plain results are not eligible for synchronized karaoke display. | The service identifies itself as a modified LyricsPlus project. Confirm its current usage policy before relying on it as a primary source. |
| lrc.red | Metadata match/search, then TTML fetch by ISRC | Search hits are checked against title, artist, and duration before use. | No standalone content license is supplied by the response. Preserve the source link and recheck provider policy before release. |
| YouTube Music | `ytmusicapi` lookup by video ID | This uses an unofficial YouTube Music interface, so upstream changes can break it. | The [ytmusicapi project](https://github.com/sigma67/ytmusicapi) is MIT licensed; that license covers the client library, not lyrics returned by YouTube Music. |

## Matching and display rules

- Prefer a direct video match, then a full title or explicit bilingual title alias. Do not accept a title because it is merely a substring of another title.
- Resolve a recording with BiniLyrics' ISRC index before starting the provider fan-out. Use that code with sources that support recording-level lookup; keep the metadata-based searches as fallback.
- Require an artist match, except when title and duration agree within three seconds. If the artist matches, allow the larger duration tolerance used for alternate recordings and music videos.
- Display source links. For Unison, display its song link and the linked submitter name when provided.
- Keep results in memory only. The lookup cache is an operational cache, not a license to republish lyrics elsewhere.
- Provider outages and no-match responses are normal. The UI should keep the player usable and allow retry or source selection.

## Before adding or changing a provider

1. Record the API endpoint and first-party usage documentation here.
2. Confirm the provider permits this kind of open-source integration and determine its attribution requirements.
3. Confirm the client sends the required identification headers and respects rate limits, `Retry-After`, and caching guidance.
4. Add offline tests for response parsing, wrong-title rejection, artist aliases, duration mismatches, and provider errors.
5. Do not describe fetched lyrics as WaterMusic-authored or as openly licensed unless the source grants that license.
