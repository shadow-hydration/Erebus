# erebus automation library

Ready-made presets and scripts for Wizard101 (works on the Italian client too).
Everything is validated in CI by `tests/test_automation_pack.py` against the real parsers.

## Where to find it in the app
- **Combat tab -> Import**: the file dialog opens in `library/combat`.
- **Bot tab -> Import**: the file dialog opens in `library/bot`.
- **Scripts tab**: lists every file of `library/scripts`, `library/bot` and `library/combat` automatically (Reload to rescan).

## Why `.txt` and not `.py`
The Scripts tab runs ShadowLang bot scripts (`###shadow_expertmode`, `.txt`). It has no Python loader,
so the automation scripts are ShadowLang. They use only memory/UI-node based commands (`tp quest`,
`waitforbattle`, `entitytp`, `usepotion`, `sendkey`, `incombat`, ...), no localized text.

## Combat presets (Combat tab)
Grammar facts: no comment syntax (a `###pN` line is a client marker; its trailing text is ignored);
spells are matched by generic types `any<damage&aoe>`, `any<blade>`, `any<heal>`... (language independent).

| File | Use |
|---|---|
| 01_fast_mob_farm | mobs, 1-2 turns: enchanted AOE, AOE, single hit, pass. Heal < 35% |
| 02_boss_solo_standard | solo boss: blade, trap, blade, enchanted hits. Heal < 40% |
| 03_duo_hitter | p1 = hitter, p2 = support |
| 04_duo_support | p1 = support, p2 = hitter |
| 05_leveling_low_level | no enchant/AOE: blade + single hits. Heal < 45% |

## Scripts (Scripts tab)
| Script | What it does | Pair with |
|---|---|---|
| auto_quest_leveling | `tp quest` -> dialogue -> fight -> potion/wisps, 1..N clients | 01 (or 05 low level) |
| dungeon_farmer | sigil -> fights -> exit -> recover -> cooldown, `times 20` runs, timer per run | 02 solo, 03+04 duo |
| mob_boss_repeater | closest mob -> fight -> wisps/potion, timer per kill | 01 mobs, 02 boss |
| multiclient_sync_follow | followers stay on p1, dialogue/doors synced | 03 + 04 |
| reagent_chest_collector | sweeps Reagent/Chest/Wisp entities of the zone | any |
| potion_wisp_refill | grabs health/mana wisps until full | any |
| multibox_dialoghi_quest | 2-4 accounts: NPC dialogs + Accept / Next / Complete on every client (Italian comments) | any |
| multibox_ingresso_dungeon | 2-4 accounts: sigil X + entry prompt on every client, waits for the zone change | before a farm |
| multibox_sync_combattimento | 2-4 accounts: waits until no client is in battle, then followers to p1 | with a movement bot |
| multibox_farm_boss_loop | 2-4 accounts: enter -> fights -> exit -> potions in `loop { }` | 02 / 03 + 04 |

## Bot templates (Bot tab)
`template_dg_loop`, `template_quest_assist`, `template_boss_farm`: small editable loops (`times N`).

## Recommended combos
- Fast levelling: `auto_quest_leveling` + `01_fast_mob_farm` (levels < 20: `05_leveling_low_level`).
- Solo dungeon: `dungeon_farmer` + `02_boss_solo_standard`.
- Duo (2 clients): hook both, load `03_duo_hitter` (p1 hitter, p2 support) or `04_duo_support`, run `dungeon_farmer` (+ `multiclient_sync_follow` for questing).

## ShadowLang limits worth knowing
No arithmetic/counters (use `times N`, timers print elapsed time); no `{ cmd }` on one line.

### Variables (`setvar`)
- Declare: `setvar Pausa = 0.5`, `setvar UsaSpazio = True`. Command words (`mana`, `health`, `sleep`, ...) cannot be
  variable names.
- Use: write **`$Pausa`** (recommended): `sleep $Pausa`, `mass sendkey X, $Durata`, `mass usepotion $Vita, $SogliaMana`.
  Since v1.3.0 the bare name (`sleep Pausa`) works too; a name that was never `setvar`'d stops the script with
  `sleep: 'Pausa' is not a number - ...` instead of a Python ValueError. Before v1.3.0 `sleep Pausa` always failed.
- Test: `if UsaSpazio = True { ... }` (True / False, numbers or text).

### Waits
- `mass waitforzonechange completion` = wait for the zone change to START and to END on every client. Do not put a
  plain `mass waitforzonechange` before it: that waits for a second zone change.
- `mass waitforbattle completion` first waits until EVERY client is in battle. To wait for the end of a battle that
  maybe not every client joined, use `while any incombat { sleep 0.5 }`.
