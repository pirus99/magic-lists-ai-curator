# ListenBrainz similarity algorithms

Artist Radio and Song Radio can ask ListenBrainz to find similar artists or recordings.
The **Algorithm** menu offers the same six short, easy-to-read names in both places.

Behind the scenes, MagicLists maps each name to the full algorithm identifier expected by
the ListenBrainz Labs endpoint. Artist and recording recommendations use separate mappings,
because each endpoint accepts different algorithms.

## Choosing an algorithm

| Name | What it is for |
|---|---|
| **5Y Balanced** | The default, general-purpose choice. A good place to start. |
| **20Y+** | Looks across a much longer history, to find similarities that span many years. |
| **25Y Deep** | Uses the longest history window and a more selective recommendation setup. |
| **3M Recent** | Favors more most similarities. The lookback period differs between artist and recording recommendations, so treat “3M” as a preset name rather than an exact promise. |
| **20Y Broad** | Uses a long history; its Artist Radio version is tuned to return a broader set of recommendations. |
| **5Y Light** | Uses roughly five years of artist listening history, like **5Y Balanced**. Its Song Radio version uses listening counts rather than a fixed time window. |

These are presets, not guarantees about the results. ListenBrainz recommendations depend on
the available listening data, and the same preset can behave differently for artists and
recordings. If you are unsure, start with **5Y Balanced** and try another option if the
results are too narrow, too broad, or not recent enough.

If you want to look up the full algorithm identifiers, see the top of backend/services/listenbrainz_service.py file.

## What happens to the recommendations?

For Artist Radio, MagicLists checks which recommended artists are in your selected music
library. For Song Radio, it matches recommended recordings against your library. The
algorithm finds candidates; it does not directly decide the final playlist.
