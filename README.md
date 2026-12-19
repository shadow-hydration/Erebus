# Erebus

Wizard101 utility and overlay GUI for Windows: multi-client control, questing and dungeon bots, combat
configs, quick teleports, a freecam with live speed control and a reverse-engineering workbench (RE Studio),
all in a native PyQt6 interface. Local-first: no telemetry, no Discord RPC, no remote ban-list check.
User data lives in `%APPDATA%\Erebus` (override with the `EREBUS_HOME` environment variable).

**Version 1.3.0**

### New in 1.3.0
- **Fast Launcher** (Launcher page → *Start the game*). **Fast launch** starts `Bin\WizardGraphicalClient.exe`
  directly, without the patcher and its endless file check, with editable arguments (default, Italian server:
  `-L login-it.eu.wizard101.com 12000 -A it`). Settings → Launcher → *Fast Launcher*: change / reset the arguments
  (e.g. another server), saved when you leave the field; choose `WizardGraphicalClient.exe` by hand when the game folder
  is not detected (running client → saved path → registry → standard folders → shortcuts). **Normal launch
  (patcher)** stays available for official game updates. Missing exe, refused permissions (incl. elevation) and bad
  arguments are shown in plain words under the buttons.
- **Italian translation (.wad)** (Settings → *Italian translation (.wad)*): *Import .wad…* checks the file (exists, not
  empty, KIWAD archive) and stores it; *Apply translation* backs up the game's file first
  (`Data\GameData\Locale_it-Root.wad`, or the archive with the same name as the imported file) and installs it;
  *Restore original* puts the vanilla file back in one click. Nothing is written while Wizard101 or its patcher is
  running (or when that cannot be checked); writes are atomic and verified by SHA-256; after a game update the new
  official file becomes the backup. Status: *Original* / *Italian translation active*. `.wad` files in `patches\` or
  `translations\` next to Erebus are offered first. The normal launch puts the official file back: re-apply afterwards
  or use Fast launch.
- **`Documents\Script`** (`Documenti\Script`): found through the Windows known-folder API (OneDrive, user names with
  spaces / accents, moved Documents), created at start-up and seeded with the bundled scripts and bot templates
  **without ever overwriting your files** (an untouched copy is updated with a new Erebus, an edited or deleted one is
  left alone). Scripts of the old `%APPDATA%\Erebus\bots` folder are copied once (never moved). The Scripts page lists
  the folder live (it rescans when a file changes), *Import* copies there, the Bot page opens / saves there, new
  buttons **Open Script folder** and **Refresh list**. With `EREBUS_HOME` set (portable / tests) the folder is
  `<EREBUS_HOME>\Script`; `EREBUS_SCRIPTS_DIR` overrides it.
- **`loop` fixed in bots.** A ShadowLang script written without the `###shadow_expertmode` line was listed as valid
  ShadowLang but ran in the legacy line parser, which read `loop {` as a client name (*IndexError: list index out of
  range*). The Scripts list and the runner now take the same decision. Also: `LOOP` / `loop` with the `{` on the next
  line, `loop N { … }` (= `times N`), and in legacy bots `loop [N]` / `loop:` … `endloop` and `break`. A loop that does
  nothing that waits can no longer spin the CPU or flood the log (≥ 20 ms per ShadowLang iteration, ≥ 50 ms legacy).
- **Bot audit fixes:** `mass waitforbattle / waitfordialog / waitforfree / waitforwindow / waitforzonechange` in
  ShadowLang polled only the **last** client (closures bound late), now every client; background `waitfor` tasks are
  cancelled on Stop / kill / restart and `restart` no longer leaves extra tasks; legacy `waitfordialog completion`
  never waited for the dialog to close; a legacy line with an unknown client or command now says so instead of
  *IndexError* or being skipped silently; a legacy `kill` stops cleanly. The per-client `[clickwindow]` and `[tp]` log
  lines and the legacy `log` command now reach the Scripts console.
- **Friend TP key is now Ctrl+8** (an untouched plain 8 or the untouched 1.2.5 default Ctrl+B is moved once; a key you
  chose is kept).
- **Combat Cam: every spell of every duelist.** 1.2.5 only reacted to pips going down and used the first cast of a poll,
  so 0-pip spells (blades, shields, traps, wands, NPC basic attacks) were never seen and an AoE was "one cast, then
  nothing". The poller now also reads each duelist's hanging effects and auras (with their beneficial / harmful
  disposition), stun, seat, the team acting first and the duel's global effect; `src/combat_cast.py` turns them into
  casts and landings with their caster (open pip cast → drain heal / consumed blades → execution order) and targets.
  Each spell gets a caster shot (over-the-shoulder or low three-quarter), then a target shot: whip to a single target,
  wide lateral pan over every target of an AoE / bubble, beneficiary shot for blades / shields / heals. Casts seen
  together are queued, never dropped; the camera goes to the duelist expected to act next, so 0-pip casters are
  framed before their spell lands; detection re-arms every poll and every round.
- **Combat Cam direction**: planning and waiting alternate a repertoire of shots (slow lateral dolly, low heroic shot
  behind the team, high diagonal wide shot, shot / reverse shot, slow zoom on your wizard on a critical turn, breathing
  orbit), never the same twice in a row, blended with smootherstep + springs on both position and aim; long moves arc
  around the arena instead of crossing it.
- **Combat Cam micro-stutter removed**: the pose is written at ≥ 240 Hz (the chosen Smoothness × 2–4) so it no longer
  beats against the game's frame rate; duelists lift the camera along a smooth dome instead of a hard sideways push
  (which kinked the speed and could flip it to the other side of two close duelists); floor / radius limits are soft
  knees; centre / positions from the poller glide (targets only, never the camera); the wait ends with a perf_counter
  spin, the thread runs above normal priority with a 1 ms GIL switch interval and both memory writes go back to back.
- **On-screen texts**: the HUD bar and the Mini-Map wipe their whole canvas before each paint (no ghost of an older
  text or dot over the game); the Boss Rules banner replaces the previous one, fades out over its last 0.4 s and a
  duel banner is closed at once when its duel ends (pinned too).
- **Compact window (~1000x650)**: pages can scroll (`Page(scroll=True)`) instead of squeezing their panes. Launcher:
  the CLIENTS list keeps at least 2 whole cards, an empty Account Manager is a small box sized by its rows. Scripts:
  toolbar on top, table / preview (6 whole lines) / console in a resizable vertical splitter, the *Show unrecognized /
  invalid* checkbox centred on the button row. The Client / Zone / Position / Orientation strip
  (`src/ui/widgets/telemetry_strip.py`) is one row when it fits, one row with elided values (full text in the tooltip)
  on a window lower than 760 px, else a slim 2×2 grid. Teleports: World / Zone / buttons wrap. `gui_smoke` audits
  1100x700 and 1000x650.
- **Scripts texts**: subtitle and banner name `Documents\Script` (IT `Documenti\Script`), and the banner counts the
  rows the table shows by origin (`Found 3 script(s): 3 in Documents\Script`); the Origin column reads Script /
  Downloads / Extra.
- **Top bar quest counters**: `Quests 9/12 · World 84/109` (IT `Missioni` / `Mondo`) instead of `Z` / `W`, with a
  tooltip line saying they count quests, not the zone number. Inside an interior that counts with a zone the place
  is `Dark Water Trench (Skall of War)` (the game's interior name when known, else the cleaned folder name).
- **Combat Cam follows every cast in the Fluid orbit too** (*Follow casts in the Fluid orbit*, `combat_cam_follow_casts`,
  on by default): soft caster → target shots, no shake, then a glide back into the orbit. An impact seen less than
  1 s after its caster's shot started waits for it (the client may move HP at the card reveal) and a caster + impact
  beat lasts at least 3 s. Diagnostics: the State Poller counts every signal (phase, round, +184, +120, HP, pips,
  team, +188, +348, +432/+464, +80, positions) and logs once per duel the first one that reads None / 0 / fails, with
  the fallback used, plus one `[combat-cam] duel signals` and one `duel over` summary line (how many beats came from
  pips, blades, turn order...).
- **4 multibox scripts** seeded in `Documents\Script` (never over a user file): `multibox_dialoghi_quest.txt`,
  `multibox_ingresso_dungeon.txt`, `multibox_sync_combattimento.txt`, `multibox_farm_boss_loop.txt` (ShadowLang,
  commented in Italian, 2–4 accounts).
- **ShadowLang variables in numeric arguments**: `sleep Pausa` stopped every script that used it with *ValueError:
  could not convert string to float: 'Pausa'* (the VM evaluated a bare identifier to its own text).
  `sleep` / `sendkey` / `usepotion` / `teleport pN` now resolve a `setvar` variable written `$Name` (recommended)
  or `Name`, and an unknown name is a readable `VMError`; `setvar X = True` stores True; `usepotion Var, 20` reads
  the second threshold too. See `library/README.md` → *Variables* and *Waits*.
- **Script waits**: `waitforzonechange completion` already waits for the start of the zone change, so the
  `waitforzonechange` line before it made the scripts wait for a second zone change; the end of a battle is awaited
  with `while any incombat` (`waitforbattle completion` first waits for every client to be in battle). Fixed in the
  4 multibox scripts, `dungeon_farmer.txt`, `multiclient_sync_follow.txt`, `template_dg_loop.txt`;
  `tests/test_v130_multibox_run.py` runs them on a mocked VM.
- **Friend TP (Ctrl+8)**: the online friends list is read once the client filled it (up to 3 s: the first press used
  to read it empty → *No friends online* + 15 s cooldown); p1 is looked up by character name, then by friend icon
  1/50; the error says what is missing; the hotkey retries after 3 s.
- **Hotkey diagnostics**: a read-only key-state probe logs why a bound combination did not reach Erebus (keypad digit
  instead of the number row, no Wizard101 window in front, Windows delivered no hotkey message).

### New in 1.2.5
- **Combat Cam, smooth at 60 / 90 / 120 Hz** (Camera page → Combat Orbit Cam). The old spectator orbit wrote the
  camera from the backend event loop at an uneven ~30 Hz and, every 1.5 s, stopped to scan the whole UI and entity
  list for the duel centre, then snapped to it: that was the stutter. Now a **State Poller** (~10 Hz, read only: duel
  phase, round, circle centre, every duelist's HP / max HP / pips, positions every 3 s) feeds a **Camera Motion Loop**
  on its own thread (`time.perf_counter()`, dt clamped) that never reads memory and writes the pose in two calls.
  Position and aim follow critically damped springs, yaw / pitch an exponential smoothing along the shortest arc
  (no jump across ±180°). The radar / Mini-Map circle is pushed at most 20 times a second.
- **Cinematic direction** (`CinematicCombatDirector`), driven by real duel values: planning → slow orbit with a soft
  vertical *crane breathing*; a duelist spending pips during the execution phase → low heroic **dolly-in** on the
  caster; then a sweeping move along the caster → target axis (aerial crane, S / figure-8 or grazing fly-by, never the
  same twice in a row); an HP drop → soft **whip** to whoever is hit (dramatic close-up on your wizard for a heavy hit),
  **camera shake** sized by the damage % (none on tiny hits) and a short hang; victory → closing ascending spiral, then
  the normal camera comes back. Safety: never under the arena floor, never inside a duelist, never too far from the
  duel; released at once when the duel ends, on a zone change or when switched off.
- New controls, saved and applied live: **Direction style** (`Fluid orbit` · `Cinematic direction` (default) ·
  `Extreme action`), **Camera shake** 0–100 % (default 60 %, 0 = off), **Smoothness** 60 / 90 / 120 Hz (default 90).
- **Mini-Map** moved 70 px further left (**340 px** from the game window's right edge): clear air between the map and
  the open Friends list at any resolution (a v1.2.4 default of 270 saved by *Reset* moves too; other values are kept).
- **Mini-Map background opacity** (Settings → Overlays and the Radar page, 0–100 %, **default 0 %**): at 0 % the
  square, its border and the distance rings disappear and only the dots (you, allies, enemies, quests / sigils) and N
  stay over the game; the existing opacity still fades the dots. Settings → Overlays now has all three live Mini-Map
  controls: *Offset X*, *Offset Y*, *Background opacity*.
- **Combat never starts by itself.** Entering a battle with nothing switched on no longer starts the Combat bot
  (`modules combat` in the status bar) nor clicks anything: the cause was the default Combat key, a plain **9**, read
  while the game is focused. The default is now **Ctrl+9** (an untouched old 9 is moved once; a key you chose is
  kept). New **Settings → Combat → Start automatically in battle** (default **off**). Clicks from the Combat worker
  are refused while Combat is off, it waits for a readable duel before playing, and the protected Crown Shop corner
  never shrinks below 115 × 100 px (a low UI scale read on the first battle tick used to shrink it).
- **`mass clickwindow` fixed** (legacy and ShadowLang bots). Since the 1.2.2 click guards, a window that exists but is
  hidden on ONE client raised an error: the legacy bot stopped, ShadowLang also cancelled the click on every other
  client. Now each client is handled on its own and logged (`clicked` / `window not found` / `click refused: …`), the
  bot keeps going, a visible node is preferred over a hidden one with the same name, names are matched ignoring case
  and spaces (and one missing / extra container level is tolerated when the top window matches), and a client that
  hangs times out after 10 s. Legacy `click X Y` works again.
- **No more teleport spam.** Friend TP (hotkey, bots, questing) tries at most 3 times with a short backoff, never
  retries what cannot work (no friends online, friend not in the list, click refused), then waits 15 → 120 s before
  that client tries the same friend again, with a readable error. Raw XYZ / quest TP refuse an invalid target (missing,
  NaN, out of range, the (0, 0, 0) of a client without a quest). The online friends list is found on Italian clients
  too and is cycled at most 8 times; popups are clicked at most 10 times. **Friend TP key is now Ctrl+B** (an
  untouched old 8 is moved once).

### New in 1.2.4
- **Boss Rules popup (always on top, top centre of the game window)**: when the tracked quest's goal or the current
  duel shows a boss with known cheats, a short banner appears (boss name, one-line summary, countdown, default 12 s;
  the mouse over it pauses the countdown). *Read rules* expands every rule with a coloured badge (Forbidden /
  Interrupt / Round / Phase / Tip); 📌 pins it (no auto-hide, draggable during the duel), 🌐 opens the boss page on
  the Wizard101 Central Wiki, ✕ closes it for this duel / zone / quest. It never takes the keyboard focus from the
  game. Bosses are recognised by the enemy's lang key (same on IT and US clients), then by the Italian or English
  name. Settings → Overlays: on / off, alert duration (5–30 s), *Preview popup*. Quests page → *Boss Rules*: search
  every boss, *Show in AOT*, and your own rules / translations in `boss_rules_custom.json` (Erebus data folder).
- **Offline boss database** `data/boss_rules.json`, built by `tools/build_boss_rules.py` (MediaWiki API of Wizard101
  Central, `Category:Cheating Bosses`, 50 pages per request, local cache, `--refresh` / `--limit` / `--from-cache`,
  `--import-export` for a browser Special:Export file) and cross-referenced with the game's `Root.wad` for the
  `WizardMobs_…` lang keys and the Italian names. Erebus never goes online for it while playing. When this release was
  built the wiki API answered 403 (Cloudflare bot protection), so the shipped file holds a short curated list of
  cheating bosses with their EN / IT names and lang keys but **no rules** (nothing invented): rebuild it with the
  script from a network that can reach the wiki, or from a Special:Export file.
- **Mini-Map clear of the Friends button and the Friends list**: default place 270 px from the game window's right
  edge (was 16 px; 340 px since 1.2.5), 48 px from the top; *Mini-Map offset X / Y* in Settings → Overlays, applied live; dragging the
  unlocked map stores the new offsets, so it follows the game window at any resolution.
- **Deck Viewer**: item cards switched off in the spellbook (red X) are no longer counted (the deck said 16 cards for a
  10-card deck): they come from the deck's exclusion map and are shown dimmed as *(off)*. The Treasure Cards table
  keeps the full card names (the Card column stretches with a minimum width; Qty / Pips compact, School fitted).

### New in 1.2.3
- **Active quests recognised on every client language** (the Quests page said `0 active` on the Italian client): an
  active quest is matched to the catalog by its quest id (remembered after the first match), then by its title key
  (`QuestTitle_…`, identical on the IT and the US client), then by its shown title against both the Italian and the
  English name. Most main-story quests had no title key in 1.2.2 (only the last quest of each chapter is named by a
  game badge), so a main quest such as Akashic City's never matched: the catalog generator now also reads the zone
  files of every world (`gamedata.bin` / `triggers.xml`), which pair each quest with its title key, and the chapters
  no badge names (Ahmarra: Western Sea, Eastern Sea, Forbidden City, Dark Water Trench). The catalog now has 1183
  quests (Ahmarra 109).
- **Progress calculated from the main quest in the quest book**: when the character's quest book holds a main quest
  of the storyline, every main quest before it is counted as completed, in the world and in each zone, with no ticking
  by hand. The HUD (`Z d/t · W d/t`, IT `Z` / `M`) and the Quests page update at once and lose their `?`. Storyline
  order: quest numbers inside a chapter (`AH-BLUE-MAIN-001..004`) and, for worlds with numbered zones (Ahmarra,
  Wallaru, Mirage, Empyrea...), the zones in number order; older worlds (Wizard City, MooShu...) only inside each
  chapter. The game files have no quest templates, so this order is derived, not read.
- **Quests page**: the current main quest is named at the top, the active quests are highlighted (`active`) and the
  zone holding them opens by itself; quests completed by the storyline show `done (story)`; a line says whether the
  world's progress comes from the main quest in the quest book or from local ticks only, and a world without any main
  quest in the quest book is never given invented numbers. Side-quest ticks are kept and merged; unticking a quest
  the storyline completed is kept as a correction; `Recalculate from active quest` takes the storyline position
  again from the quest book.

### New in 1.2.2
- **No more Crown Shop clicks / frozen mouse after fleeing a dungeon**: fleeing and re-entering the same dungeon could
  leave the combat buttons in the game's UI tree hidden with a collapsed (0, 0) rectangle, so a click landed on the
  Crown Shop button in the top-left corner and the mouseless hook kept the real mouse frozen. Every UI click now
  requires the node and all its ancestors to be visible, the client not to be loading and a real rectangle (> 4 px,
  not at (0, 0), not on the Crown Shop corner unless the node is the Crown Shop itself). The mouseless hook is
  released on any error, zone change, loading screen or runner stop, and a watchdog releases it after 1.5 s without a
  click. If the Crown Shop window is open, Combat / Sigil / Questing / Dialogue release the hook and wait until it is
  closed instead of clicking.

### New in 1.2.1
- **HUD bar clear of the Crown Shop**: the bar now starts 124 px from the left edge of the game window (it covered the
  Crown Shop button). `Settings -> Overlays` has `HUD offset X` (0-600 px) and `HUD offset Y` (0-200 px), applied live;
  dragging the unlocked bar updates them, `Reset HUD position` goes back to 124, 8. A bar dragged in 1.2.0 keeps its place.
- **Quest counters for every world** (`Z d/t · W d/t` on the HUD and in the window header): the quest catalog now lists
  every world and zone of the game (22 worlds, 198 zones, 858 quests on the current client), main + side quests
  (`main` / `side` flags), so recent worlds like Ahmarra, Wallaru, Novus, Lemuria and Darkmoor and the folder-based zones
  of the older worlds (Wizard City, MooShu, Krokotopia...) all have totals. Interiors and sub-zones count with their zone
  (`Ahmarra/Interiors/AH_Z07I07_ZandersAkasha` -> Akashic City zone). `?/total` means nothing is tracked yet for this
  character there, never a fake `0`; a place that is in no zone of the catalog shows `?/?`.
- **Quests page** (sidebar, after Radar): world selector (default: the selected client's world), a summary (total,
  completed, active now, progress bar, filter All / Main / Side) and every zone of the world with `completed / total`,
  the wizard's zone highlighted, its quests listed below. Completed quests are tracked **per character on this PC**
  (`%APPDATA%\Erebus\quest_progress.json`): a catalog quest that leaves the in-game quest log is ticked automatically
  (two reads in a row, to ignore bad reads), and you can tick quests by hand or use `Mark zone completed` /
  `Reset zone` to align quests finished before Erebus. The game client keeps only the active quests in memory, never a
  list of completed ones.

### New in 1.2.0
- **Dynamic Chameleon** (`Settings -> Appearance`, Liquid Glass 3D only, off by default): the accent colour and the glass
  reflections glide (about 0.8 s) to a curated palette of the world the selected client is in: Wizard City,
  Krokotopia, Marleybone, MooShu, Dragonspyre, Grizzleheim, Celestia, Wysteria, Zafaria, Avalon, Azteca, Khrysalis,
  Polaris, Mirage, Empyrea, Karamelle, Lemuria, Novus, Wallaru, Aquila, Arcanum, Darkmoor, Ahmarra. Every palette is
  contrast-checked (accent >= 4.5:1 on the darkest and brightest glass, white button text >= 4.5:1); housing and unknown
  places keep your own accent. The number of restyle steps adapts to the speed of the machine.
- **Low HP warning** (same place, optional): the window rim pulses softly red while the selected wizard is in a duel
  under 25 % HP.
- **Choreographed formations** (Workspace Sync Bar, 2+ hooked clients): `Stack` (classic ring, default), `V formation`
  (behind the leader, left / right), `Bodyguards` (at the leader's sides), `Single file` (behind, opposite to the
  leader's facing) and `Rotating orbit` (the others circle the leader slowly), with a distance slider (40-400). Used by
  Follow and Sync teleport; the maths is in `src/formations.py`.
- **Post-Duel Report & DPS meter** (Stats page + a popup at the end of a duel): every participant's HP is read twice a
  second during the duel; the card shows result, duration, rounds, damage MVP, record hit and per-participant damage
  bars, plus damage taken / healed. Damage dealt is credited to the participant that had just spent pips; what cannot
  be tied to one caster (DoTs, 0-pip spells, two casts at once) is shown as `Unattributed`, never guessed. Team totals
  are exact. `Export PNG`, `Copy image` and `Copy text` (Discord ready).

### New in 1.1.3
- **Sync sigil exit** (Workspace Sync Bar, mirrored in `Settings -> Sigil`, off by default): when 2 or more hooked clients
  wait on the same dungeon sigil countdown and one of them walks off it, the others still counting are moved next to it
  (ring around it, with one farther fallback step if the countdown stays). The countdown is read from the game's own
  `MinigameTimer` window (`timerWindow` / `countdownToTeleport`, "Countdown To Join"). It never fires when the countdown
  reaches 0 and the group enters the dungeon (loading screen / zone change), only after a real move of 35+ units on
  two consecutive polls, and a 2.75 s cooldown keeps the moved clients from re-triggering it.
- **In-combat freecam modes** (Camera page): `Free freecam` (as before) or `Spectator orbit`, an arena-style camera that
  circles the duel and always looks at its centre (barycentre of the participants, the player as fallback). Selectable
  only while the selected client is in a duel; at the end of the duel, on a zone change or an unhook the orbit stops and
  the normal camera is restored. Radius, height, speed (0 = fixed framing), direction (`Reverse`) and angle 0-360°;
  radius / height / speed / direction are saved. The Radar 2D / 3D / Mini-Map draw the orbit circle and the camera.
- **Much wider radar zoom**: six new zoom levels below the old ones (down to 0.0015 px per unit: a whole zone at a
  glance) on the Radar 2D, 3D and the Mini-Map; the start zoom is unchanged and a saved Mini-Map zoom is migrated.
  Rings / grid space themselves (60 px minimum, labels like `25k`), drop-lines are hidden when they would be < 3 px.
- **Stats 3D** (Stats page): the selected duel participant's Damage, Resist, Accuracy, Critical, Pierce, Power Pip and
  Outgoing / Incoming (charms, wards; per school) as a 3D radar or 3D columns, drawn with QPainter. Drag to rotate,
  double click to reset, hover for exact values, `Caster vs Target` overlays the other circle slot. Only values read
  from the game are drawn (`n/a` otherwise). The text panels and the Kill calculator are unchanged.
- **Deck viewer**: the deck name is read again (it was empty on every client).

## Features
- **Launcher / clients**: attach to running `WizardGraphicalClient.exe` instances, tile windows, hook/unhook/kill/relaunch, optional auto-attach.
- **Hotkeys**: per-action key bindings that are active **only while a Wizard101 window is in the foreground**.
  Typing keys (letters, digits, space) are polled, never registered system-wide, so they never block typing in other
  apps or in the GUI. Only the show/hide overlay key is global (`Settings -> Keybinds`, remappable live).
- **Freecam**: toggle with `F1`; the mouse wheel changes the camera speed while the freecam is on and Wizard101 has the focus
  (scroll up `x1.2`, scroll down `/1.2`, middle click back to `1.0x`). Speed uses a lightweight software-delta backend
  (about 60 Hz) that scales the game's own movement, so it works with any movement key and for both speed-up and slow-down.
  Disable it with `freecam_scroll_speed` in Settings.
- **Teleports**: World -> Zone -> Waypoint list with quick search, a `Current Zone` shortcut, one-click `TP` and
  `Save Current Pos` for your own waypoints (add, rename, delete). The teleport is refused with a clear message when the client is in another zone.
- **Radar** (new in 1.1.0): live 2D map of the selected client's zone at 20 FPS (wheel zoom, optional rotation with
  the view, legend) showing you, the other clients, mobs / bosses, NPCs, reagents, chests, portals, interactables and
  the quest goal. The entity scanner filters by type and name, sorted by distance; double click or right click to
  teleport there (refused in combat, while loading, in another zone or too far away) or to aim the freecam at it.
  Extra name rules can be added in `%APPDATA%\Erebus\radar_rules.json` (`{"reagent": ["..."], "chest": [...]}`).
  Since 1.1.1 the map pans freely: drag with the left button (a "free pan" badge shows that it no longer follows you),
  zoom on the cursor with the wheel, `Recenter` / double click on an empty spot / `Home` to follow your wizard again.
- **Radar 3D** (new in 1.1.2, Radar page only): a `2D / 3D` switch above the map. The 3D view is drawn with QPainter
  (no OpenGL) from the same snapshots as the 2D map: left drag orbits (tilt 15-85°), right drag / `Shift` + drag /
  middle drag pans, the wheel zooms, `Recenter` / `Home` / `C` / double click on empty space follow your wizard again
  with the default angles; `Follow wizard heading` turns the view with you. A grid at your height and dashed
  drop-lines show what is above or below you; `Zone outlines` draws the zone's static collision shapes when they are
  already cached (never computed for the view). Click, tooltips, `Teleport here` and `Look in Freecam` work as in 2D.
  The Mini-Map stays 2D.
- **Other players** (new in 1.1.2): other people's wizards in your zone (purple hollow diamonds) on the Radar 2D / 3D and
  the Mini-Map, with their own toggle next to `Other clients` (your hooked clients). Read from the zone entity list
  (template `Player Object`, minus your hooked clients by global id and position), refreshed with the zone scan
  (about every 2 s); names are not read, so they show as "Other players".
- **Mini-Map overlay** (new in 1.1.1, off by default): a small always-on-top radar of the selected client over the game
  (windowed or borderless). Toggle it on the Radar page, in `Settings -> Overlays` or with the global key `Alt+M`
  (remappable). Locked it lets every click through to Wizard101; unlock it to move / resize it. Opacity and zoom are saved.
- **HUD bar** (1.1.1): `CLI / BOT / SPD | World d/t · Zone d/t` at the top-left of the game window (it used to cover the
  window buttons), draggable when unlocked, with a reset in `Settings -> Overlays`. Since 1.1.2 it is transparent by
  default (outlined text, readable on bright scenes); `HUD background` in `Settings -> Overlays` adds a dark plate. The
  counters (1.2.1) are the main + side quests of the zone and the world from the game's own badge files
  (`data/quest_catalog.json`, rebuilt with `tools/build_quest_catalog.py --game "<Wizard101 folder>"` after a game patch);
  main quests a chapter badge only implies by its numbering are counted without a title. "Done" comes from the local
  tracker of the Quests page (`?` until something is tracked for the character in that zone).
- **Deck viewer** (Deck page, new in 1.1.2, read only): the selected client's equipped deck and Treasure Cards with
  copies (`×3`), school, pip cost and spell type, totals, average pip cost, school bars, school filter, name search and
  `Copy deck summary`. Card names / schools / types come from the game files (`Root.wad`, localized), pip costs from
  the spells the client has loaded (unknown costs show `?`, never a guess). Sections the client does not expose say so.
- **Liquid Glass 3D theme** (new in 1.1.2, `Settings -> Appearance -> Theme`): translucent layered glass surfaces with
  light / shadow rims, glass intensity and tint controls (with reset), applied live. On Windows 11 the window also gets
  the native Acrylic backdrop (Mica on 21H2); elsewhere it falls back silently. `Classic dark` stays the default.
- **Kill calculator** (Stats page, new in 1.1.0): damage estimate of every damage spell in the hand of your hooked
  clients against the chosen enemy (school damage, pierce vs resist, critical vs block, blades, traps, shields,
  auras, random ranges) with a `LETHAL` badge, plus the live round counter and the spells seen per participant.
- **Boss notes** (Stats page): your own cheats / strategy notes per boss, shown when that enemy is in the duel and
  saved in `%APPDATA%\Erebus\boss_cheats.json`.
- **Multi-client sync** (Workspace page): Follow leader, Sync teleport, Mass interact (X), Potion / mana check
  (optionally drinking where needed) and Staggered combat join to choose the slot order.
- **Cinematic camera** (Camera page): Arena Orbit, Tactical top-down, Low Hero and Free presets in one click, plus
  Auto-Orbit with live speed, radius and height; turning it off restores the normal camera.
- **Engine health** (Dev Utils): OK / WARN / FAIL lights for build profile (IT/US + hash), native hooks,
  camera / freecam, duel / stats and OrderedWorlds, with the full diagnostic report one click away.
- **Bot, Combat, Camera, Deck, Flythrough, Stats, Dev Utils, Console, Settings**: native pages.
- **Scripts**: bot scripts (`.txt`) with live validation, pause/resume/stop and per-line error diagnostics.
- **Overlay / HUD**: global show/hide hotkey, click-through HUD, command palette (`Ctrl+K`).
- **RE Studio**: memory/type inspection tools and the `Erebus offset / AOB report` diagnostic.
- **Languages**: English (default) and Italiano, switchable live.
- **Auto-updater**: checks the official GitHub Releases (or the repository set in `Settings -> Updates`) in the
  background, only for published releases; a newer version shows a small banner with the changelog and a link to the
  download page. Installing stays a user action (`Settings -> Updates`: verifies the `.sha256`, swaps the exe and
  restarts); user data is never touched. The startup check can be turned off in Settings.

## Install (prebuilt)
1. Download `erebus-vX.Y.Z-win64.zip` from the Releases page.
2. Extract it and run `erebus.exe` (keep the `_internal` folder next to it). Log in your Wizard101 clients first.

The game path is auto-detected (running client, saved setting, registry, standard folders, Steam, shortcuts).
A path is valid only with `Bin\WizardGraphicalClient.exe` and `Data\GameData`.

## Engine (`src/erebus_core`)
Erebus no longer depends on `wizwalker` at runtime. The native layer uses only the Python standard library and
`ctypes` (Win32: `OpenProcess`, `ReadProcessMemory`, `WriteProcessMemory`, `VirtualAllocEx`, `VirtualProtectEx`, ...):
- `process.py`: typed reads/writes, MSVC x64 `std::string` / `std::wstring` / `std::vector` / `std::map`, every
  followed pointer validated against user space (`0x10000..0x7FFFFFFFFFFF`).
- `scanner.py` + `rtti.py`: AOB scanner on executable sections, PE32+ parser, MSVC RTTI and KingsIsle reflection
  (class name <-> vtable).
- `discovery.py` + `build_profile.py`: offsets are discovered offline from `WizardGraphicalClient.exe` (IT and US
  signatures, class vtables, hook sites) and cached per executable SHA-256 in `%APPDATA%\Erebus\build_profiles\`.
  A game patch produces a new hash, hence a fresh discovery.
- `hooks.py`: idempotent named hooks with verified restore (crash ledger + restore at exit).
- `client.py` (`ErebusClient`), `camera.py`, `duel.py`, `ui_tree.py`, `worlds.py`: typed domain API.

## Run from source
```
uv run python erebus.py                 # uv workspace (Python >= 3.13)
.venv\Scripts\python erebus.py          # or any env with the dependencies installed
```
Needs the native modules `wizlaunch` and `kinif` (maturin wheels from `libs/`). Without `wizlaunch`
the Launcher reports an explicit error instead of crashing.
Flags: `--no-hook` (UI only), `--smoke-test <seconds>` (start, verify, exit).

## Build the `.exe`
```
build_exe.bat                  # -> dist\erebus\erebus.exe (PyInstaller onedir, with _internal\)
dist\erebus\erebus.exe --smoke-test 5
```
Optional: build `libs/wizpatch` with cargo first; it is bundled when present.
`release.bat` (see `scripts/release.py`) packages the build and its `.sha256`.

## Scripts and library
The `library/` folder ships ready-made content, validated by `tests/test_automation_pack.py`:
- `library/combat` presets (Combat tab -> Import), `library/bot` templates (Bot tab -> Import),
  `library/scripts` automation scripts (Scripts tab lists them automatically).
- Details and recommended combos: [`library/README.md`](library/README.md).

Scripts tab behaviour:
- Scans `Downloads`, `%APPDATA%\Erebus\bots` and `extra_script_dirs`; unrecognized `.txt` are hidden unless *show unrecognized / invalid* is ticked.
- Scripts start with the `###shadow_expertmode` header.
- **Run / Pause / Resume / Stop**, **Import** (copies, never modifies the original), **Reload**.
- Errors show in the Console as `file:line: Type: message` plus the source line.

## Shortcuts
| Key | Action |
|---|---|
| `Insert` (`overlay_hotkey`) | show/hide overlay (global); hidden = click-through HUD |
| `Ctrl+K` | command palette |
| `Ctrl+Alt+1/2/3` | profile Questing / Farming / Pet (global) |
| `F1` | freecam on/off (Wizard101 focused) |
| mouse wheel / middle click | freecam speed up-down / reset to `1.0x` (freecam on, Wizard101 focused) |

Palette: `run <script>`, `stop bot`, `pause bot`, `resume bot`, `scan downloads`, `speed 2.5`, `tp quest`,
`tp <waypoint>`, `wp save <name>`, `tile 1|2|4`, `reattach`, `profile farming`, `test hooks`, `hud`, `overlay`.
Client hotkeys are configured in the Hotkeys tab.

## Waypoints
Default worlds and zones ship in `data/waypoints.json` (read-only). Your own points are stored separately in
`%APPDATA%\Erebus\user_waypoints.json`, so updates never overwrite them.

## Tests
```
.venv\Scripts\python -m pytest
.venv\Scripts\python tests\gui_smoke.py
```
`gui_smoke.py` options (environment): `SMOKE_LANG=en|it`, `SMOKE_THEME=classic|liquid_glass`,
`SMOKE_SIZES=1100x700,1024x680,1280x720`.

## License
GPL-3.0-only, see [`LICENSE`](LICENSE). The engine in `src/erebus_core/` contains code derived from WizWalker and
WizSprinter (GPL-3.0); the remaining native helpers live under `libs/`.
