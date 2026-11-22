# Changelog

All notable changes to SteamLibraryData will be documented in this file.

## [1.1.2] 

### Added
- Added Steam Store feature metadata collection, including Steam Cloud, Workshop, controller support, multiplayer, co-op, and Remote Play.
- Added persistent feature metadata storage and automatic database migration.
- Added a dedicated, expandable Steam Features filter panel in Library.
- Added multi-feature filtering with AND matching.
- Added Steam Features information to selected-game details.
- Added Check Next 25, Check All Remaining, and Refresh Oldest 25 maintenance actions.
- Integrated limited Steam Features collection into Update Missing Data.
- Added feature collection progress, cancellation, and failed-item retry support.

### Improved
- Distinguished unavailable Steam Store listings from temporary request failures.
- Prevented unavailable listings from repeatedly appearing as ordinary update failures.
- Added request pacing and rate-limit handling for Steam Store queries.
- Preserved collected feature data between application sessions.
- Added persistent Steam Features filter selections and independent expansion controls.
- Kept Steam Features filters separate from Genres / Tags and More Filters.

## [1.1.1]

### Library and Filtering

- Added Installed and Not Installed filtering based on the local Steam installation.
- Added asynchronous Steam install rescanning and selected-game install information, including opening the game's install folder.
- Added a Hide Completed shortcut for backlog browsing.
- Added installed-state filtering to Recommendations.
- Improved achievement and remaining-time filtering.
- Improved descending sorting for numeric and date-based columns.
- Reworked Genres / Tags into an inline expandable filter panel.
- Reworked More Filters so it can remain open alongside Genres / Tags, with numeric controls shown only when their corresponding filter is enabled.
- Moved the library summary directly above the game table and expanded it to show the visible/total game count and useful library totals.
- Added a hashed Steam artwork fallback while preserving existing game-description handling.
- Improved spacing, naming, and general layout of the Library filter area.

## [1.1.0]

### Added
- Added F1 shortcut for Help / FAQ.
- Added F5 shortcut for Steam Library refresh.
- Added Launch Game and Launch in Steam actions.
- Added bulk status and rating changes.
- Added right-click copy actions for Steam and HLTB information.
- Added persistent startup update preferences.
- Added Retry Failed for failed HLTB, metadata, and achievement updates.
- Added manual local database backups.
- Added validated database restore with automatic pre-restore safety backups.
- Added automatic safety backups before resetting the local database.
- Added Open Data Folder from Maintenance.
- Added Copy Diagnostic Info for troubleshooting and bug reports.
- Added protection against restoring invalid databases or databases belonging to a different Steam account.

### Changed
- Recommendations now rebuild automatically when needed on tab entry.
- Recommendation rebuilds are deferred while Maintenance is running.
- Multiple recommendation-relevant changes are coalesced into one rebuild.
- Maintenance progress rows now keep a stable layout while showing the current game.
- Long game names are elided instead of shrinking progress bars.
- Update Missing Data now performs Steam classification before enrichment.
- HLTB matching now uses broader discovery with conservative identity verification.
- Selected HLTB refreshes perform fresh lookups instead of reusing cached searches.
- Database backup and restore now use SQLite-safe backup handling.
- Automatic safety backups now use unique filenames so existing backups are not silently overwritten.
- Database restore now validates the minimum required SteamLibraryData schema before replacing the current database.
- Database restore now closes the application after replacement so data can be reloaded cleanly.
- Reset Local Database now gives a clearer explanation of what data will be removed and preserved.
- Diagnostic information now includes useful application, database, runtime, and configuration details without exposing the Steam Web API key.
- Library genre and tag associations are now loaded in bulk instead of issuing separate queries for every game.
- Settings are now written atomically to reduce the chance of corruption during a save.
- Malformed settings files are preserved for recovery instead of being silently overwritten.
- Maintenance database actions are locked while selected-game refreshes or manual HLTB matching are actively using the database.
- Colored action buttons now visibly use the disabled style when unavailable.

### Fixed
- Fixed achievement sorting so numeric progress, `None`, and `Unknown` sort separately.
- Fixed Library keyboard navigation with Up, Down, Home, and End.
- Fixed scroll-position loss during full Library refreshes.
- Fixed synchronization between selected-game HLTB refreshes and Maintenance data.
- Prevented unnecessary recommendation rebuilds after unchanged Steam library refreshes.
- Prevented database restore or reset from running while selected-game refreshes or manual HLTB matching are still writing local data.
- Prevented automatic safety backups created in rapid succession from overwriting one another.
- Improved restore validation so incomplete SQLite databases with missing required columns are rejected.
- Fixed custom primary, warning, and danger button styles overriding the normal disabled appearance.