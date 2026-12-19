# Erebus: piano rilasci (ogni 4 giorni, dal 19 dic 2026)

Piano aggiornato il **19 dic 2026**: **v1.3.0** è una bozza su GitHub (pubblicata per errore il 19 dic e rimessa in
bozza lo stesso giorno) e esce **ven 1 gen 2027, 17:00 UTC** come Latest; contiene tutto il lavoro delle
versioni intermedie v1.1.1 -> v1.2.5 (non escono più da sole: la catena locale `v1.1.0 -> ... -> v1.3.0` è lineare e
v1.3.0 ne è la cima). Da qui una release **ogni 4 giorni** (cadenza 3-5 giorni), alle 17:00 UTC (18:00 in Italia).

| # | Data | Versione | Contenuto previsto |
|---|---|---|---|
| 0 | **ven 1 gen 2027** | **v1.3.0** | uscita automatica come Latest (UI compatta, barra Missioni/Mondo, Combat Cam *Segui i lanci*, 4 script multibox, fix ShadowLang / Friend TP / diagnostica Ctrl+9) |
| 1 | **mer 23 dic 2026** | v1.3.1 | offset `[combat-cam]` del client IT dal log di un duello reale; nomi reali di finestre / pulsanti usati dagli script |
| 2 | **dom 27 dic 2026** | v1.3.2 | rifiniture UX multibox, eventuali tasti rapidi senza script, polish della regia |
| 3 | **gio 31 dic 2026** | v1.3.3 | bugfix dal feedback dei tester; controllo della build completa, incluso `wizpatch.exe` |
| 4 | **lun 4 gen 2027** | v1.4.0 | prossimo blocco di nuove funzionalità |

Le date e i contenuti da v1.3.1 in poi sono un piano, non un impegno: ogni release esce solo con `pytest`,
`tests/gui_smoke.py` e `build_exe.bat` verdi. **Da riallineare**: con v1.3.0 spostata al 1 gen 2027, le date di
v1.3.1 / v1.3.2 / v1.3.3 qui sopra cadono prima di v1.3.0.

**v1.0.1** è la release pubblica **Latest** dal 19 dic 2026 (quella che legge l'avviso aggiornamenti dell'app).
`.github/workflows/scheduled-releases.yml` (17:00 UTC) pubblica poi: **v1.0.2** (gio 24 dic 2026) e **v1.1.0**
(gio 31 dic 2026) solo come storico (`--latest=false`, v1.0.1 resta Latest), e **v1.3.0** (ven 1 gen 2027) con
`--latest`, che da quel giorno diventa la Latest.

---

## Come pubblicare (ogni 4 giorni)

1. Controlla il branch: `pytest`, `tests/gui_smoke.py` EN + IT (classico e Liquid Glass 3D) a 1100x700 e 1000x650
   (`SMOKE_SIZES`), `build_exe.bat`.
2. Il repo pubblico non riceve mai commit della storia privata né nomi reali di personaggi (test e documenti usano
   nomi di fantasia): controlla `git log` / `git grep` del range che stai per pubblicare.
3. Tag annotato: `git tag -a -m "Erebus vX.Y.Z" vX.Y.Z <sha>`. Push come `refs/tags/vX.Y.Z:refs/tags/vX.Y.Z`
   (il nome del tag coincide con quello del branch) e `main` portato avanti in fast-forward sulla release pubblicata.
4. Release su GitHub `Erebus vX.Y.Z` con `erebus-vX.Y.Z-win64.zip` (contenuto di `dist\erebus`) +
   `erebus-vX.Y.Z-win64.zip.sha256` (`<hex>  <nome>`), note EN come le precedenti e sezione "Da verificare in gioco".

---

## Changelog per gli utenti

### v1.1.1 (inclusa in v1.3.0, 1 gen 2027)

**IT**
- Radar: trascina la mappa in ogni direzione, zoom sotto il cursore, pulsante *Ricentra* (o doppio clic, Home, C) e
  freccia verso il personaggio quando è fuori vista.
- Nuova **Mini-Mappa**: finestra sempre in primo piano, trasparente ai clic quando è bloccata, tasto Alt+M
  (rimappabile), opacità / zoom / posizione salvati.
- Barra HUD in alto a sinistra nella finestra di gioco (spostabile quando sbloccata), con mondo · zona e il conteggio
  delle missioni secondarie del mondo e della zona.
- Impostazioni: nuova scheda *Overlay* (HUD, Mini-Mappa e il suo tasto).
- *(Se applicati i fix anticipati)* niente più clic sul Negozio di Corone né mouse bloccato dopo la fuga da un
  dungeon; HUD spostato a 124 px dal bordo, lontano dal pulsante Corone.

**EN**
- Radar: drag the map in any direction, zoom under the cursor, *Recenter* button (or double click, Home, C) and an
  arrow pointing at your wizard when off-screen.
- New **Mini-Map**: always-on-top window, click-through while locked, Alt+M key (rebindable), opacity / zoom /
  position saved.
- HUD bar at the top left of the game window (movable when unlocked) with world · zone and the side-quest counts of the
  world and the zone.
- Settings: new *Overlays* card (HUD, Mini-Map and its key).
- *(If the early fixes are applied)* no more Crown Shop clicks or frozen mouse after fleeing a dungeon; HUD moved to
  124 px from the edge, clear of the Crown Shop button.

### v1.1.2 (inclusa in v1.3.0, 1 gen 2027)

**IT**
- **Radar 3D**: vista con camera orbitale, pan, zoom, ricentra, segui la direzione, griglia; da qui selezione,
  teletrasporto e freecam.
- Radar e Mini-Mappa: categoria *Altri giocatori* con il suo interruttore.
- Nuova pagina **Mazzo**: mazzo equipaggiato e Carte Tesoro (sola lettura), con scuole, tipi e costo in pip, filtri e
  *Copia riepilogo*.
- Nuovo tema **Liquid Glass 3D** (intensità, tinta, sfondo Acrylic/Mica di Windows).
- HUD trasparente di default (testo contornato), opacità regolabile.

**EN**
- **Radar 3D**: orbit-camera view with pan, zoom, recenter, follow heading and grid; select, teleport and freecam from it.
- Radar and Mini-Map: *Other players* category with its own toggle.
- New **Deck** page: equipped deck and Treasure Cards (read only) with schools, types, pip costs, filters and
  *Copy summary*.
- New **Liquid Glass 3D** theme (intensity, tint, Windows Acrylic/Mica backdrop).
- HUD transparent by default (outlined text), adjustable opacity.

### v1.1.3 (inclusa in v1.3.0, 1 gen 2027)

**IT**
- **Uscita sincronizzata dal sigillo** (Barra Sync, disattivata di default): quando un mago esce dal sigillo durante il
  conto alla rovescia, gli altri vengono teletrasportati attorno a lui.
- Pagina Camera: in combattimento, modalità **Orbita spettatore** attorno al duello (si ferma da sola a fine duello).
- Radar: sei livelli di zoom più ampi (2D, 3D, Mini-Mappa).
- Pagina Statistiche: **Statistiche 3D** (radar / colonne ruotabili, valori al passaggio del mouse, Lanciatore vs
  Bersaglio).
- Mazzo: il nome del mazzo ora compare.

**EN**
- **Sync sigil exit** (Sync Bar, off by default): when a wizard walks off the sigil during the countdown, the others
  are teleported around them.
- Camera page: in combat, **Spectator orbit** mode around the duel (stops by itself when the duel ends).
- Radar: six wider zoom levels (2D, 3D, Mini-Map).
- Stats page: **Stats 3D** (rotatable radar / columns, hover values, Caster vs Target).
- Deck: the deck name is now shown.

### v1.2.0 (inclusa in v1.3.0, 1 gen 2027)

**IT**
- **Camaleonte dinamico** (Liquid Glass 3D, opzionale): colore d'accento e riflessi si adattano al mondo in cui sei; il
  bordo pulsa quando la vita scende sotto il 25% in duello.
- Barra Sync: **formazioni** (Gruppo, V, Guardie del corpo, Fila indiana, Orbita rotante) con distanza regolabile.
- **Report post-duello / DPS**: danni e cure per partecipante, scheda in Statistiche e popup a fine duello, esporta PNG
  / copia immagine / copia testo.

**EN**
- **Dynamic Chameleon** (Liquid Glass 3D, optional): accent colour and reflections follow the world you are in; the
  rim pulses below 25% HP in a duel.
- Sync Bar: **formations** (Stack, V, Bodyguards, Single file, Rotating orbit) with adjustable distance.
- **Post-Duel Report / DPS meter**: damage and healing per participant, card on Stats and end-of-duel popup, export
  PNG / copy image / copy text.

### v1.2.1 (inclusa in v1.3.0, 1 gen 2027)

**IT**
- HUD lontano dal pulsante del **Negozio di Corone** (124 px dal bordo); *HUD offset X / Y* in Impostazioni → Overlay,
  applicati subito.
- **Conteggi missioni per ogni mondo e zona** (`Z completate/totale · M completate/totale`), principali + secondarie;
  interni e sotto-zone contano con la loro zona.
- Nuova pagina **Missioni**: tutti i mondi e tutte le zone, missioni completate per personaggio (rilevate quando
  escono dal libro, spuntabili a mano, *Segna zona completata* / *Azzera zona*).

**EN**
- HUD clear of the **Crown Shop** button (124 px from the edge); *HUD offset X / Y* in Settings → Overlays, applied live.
- **Quest counts for every world and zone** (`Z done/total · W done/total`), main + side; interiors and sub-zones count
  with their zone.
- New **Quests** page: every world and zone, completed quests per character (detected when they leave the quest book,
  tickable by hand, *Mark zone completed* / *Reset zone*).

### v1.2.2 (inclusa in v1.3.0, 1 gen 2027)

**IT**
- Niente più clic sul **Negozio di Corone** né **mouse bloccato** dopo essere fuggiti da un dungeon e rientrati.
  - Ogni clic ora richiede un elemento visibile, un client non in caricamento e un rettangolo reale.
  - L'hook del mouse viene rilasciato a ogni errore, cambio zona o stop, e comunque dopo 1,5 s senza clic.
  - Con il Negozio aperto, Combattimento / Sigillo / Missioni / Dialoghi aspettano invece di cliccare.

**EN**
- No more **Crown Shop** clicks or **frozen mouse** after fleeing a dungeon and re-entering it.
  - Every click now needs a visible element, a client that is not loading and a real rectangle.
  - The mouse hook is released on any error, zone change or stop, and anyway after 1.5 s without a click.
  - While the Shop is open, Combat / Sigil / Questing / Dialogue wait instead of clicking.

### v1.2.3 (inclusa in v1.3.0, 1 gen 2027)

**IT**
- Le **missioni attive vengono riconosciute** anche sul client italiano. Prima la pagina Missioni diceva `0 attive`.
  Il riconoscimento usa l'id della missione, poi la chiave del titolo (uguale su client IT e US), poi il nome in
  italiano o in inglese.
- **Progresso calcolato da solo** dalla missione principale nel libro: tutte le principali precedenti nella storia
  risultano completate, nel mondo e in ogni zona. Gli `?` spariscono da HUD e pagina Missioni senza spuntare nulla.
- Pagina Missioni:
  - in alto la missione principale attuale, le missioni attive evidenziate;
  - una riga dice se il progresso viene dalla storia o solo dalle tue spunte;
  - pulsante **Ricalcola da quest attiva**; le spunte sulle secondarie restano.
- Catalogo più completo: 1183 missioni. Ahmarra passa da 82 a 109, con Mare Occidentale, Mare Orientale, Città
  Proibita e Fossa delle Acque Oscure.

**EN**
- **Active quests are recognised** on the Italian client too. Before, the Quests page said `0 active`. Matching uses
  the quest id, then the title key (same on IT and US clients), then the Italian or English name.
- **Progress calculated automatically** from the main quest in your quest book: every earlier main quest of the
  storyline counts as completed, in the world and in each zone. The `?` disappear from the HUD and the Quests page
  without ticking anything.
- Quests page:
  - the current main quest is shown at the top and active quests are highlighted;
  - a line tells whether progress comes from the storyline or only from your ticks;
  - **Recalculate from active quest** button; side-quest ticks are kept.
- More complete catalog: 1183 quests. Ahmarra goes from 82 to 109, with Western Sea, Eastern Sea, Forbidden City and
  Dark Water Trench.

### v1.2.4 (inclusa in v1.3.0, 1 gen 2027)

**IT**
- **Popup Regole Boss** sempre in primo piano, in alto al centro della finestra di gioco. Compare quando l'obiettivo
  della missione tracciata o il duello in corso mostrano un boss con cheat noti.
  - Avviso breve con nome del boss, riassunto e conto alla rovescia (12 s di default; il mouse sopra lo mette in pausa).
  - *Leggi regole* mostra tutte le regole con badge colorati: Vietato, Interrupt, Round, Fase, Consiglio.
  - 📌 lo fissa (non sparisce, si trascina durante il duello), 🌐 apre la pagina della Wizard101 Central Wiki, ✕ lo
    chiude per quel duello / zona / missione. Non ruba mai il focus al gioco.
  - Impostazioni → Overlay: attivo / spento, durata (5–30 s), *Anteprima popup*. Pagina Missioni → *Regole Boss*:
    ricerca, *Mostra in AOT* e regole personali / traduzioni (`boss_rules_custom.json`).
- Database boss offline `data/boss_rules.json` con nomi italiani e chiavi di gioco da `Root.wad`. Questa versione
  contiene solo un elenco curato di boss **senza regole**: la Wiki ha bloccato lo scaricamento automatico.
- **Mini-Mappa** spostata a sinistra della **Lista Amici** (270 px dal bordo destro), con *Offset X / Y Mini-Mappa*
  in Impostazioni → Overlay.
- **Mazzo**: le item card disattivate nel libro (X rossa) non vengono più contate (e sono mostrate attenuate); nelle
  Carte Tesoro i nomi delle carte non vengono più tagliati.

**EN**
- **Boss Rules popup**, always on top at the top centre of the game window. It appears when the tracked quest's goal
  or the current duel shows a boss with known cheats.
  - Short alert with the boss name, a summary and a countdown (12 s by default; the mouse over it pauses it).
  - *Read rules* lists every rule with coloured badges: Forbidden, Interrupt, Round, Phase, Tip.
  - 📌 pins it (no auto-hide, draggable during the duel), 🌐 opens the Wizard101 Central Wiki page, ✕ closes it for
    that duel / zone / quest. It never takes the focus from the game.
  - Settings → Overlays: on / off, duration (5–30 s), *Preview popup*. Quests page → *Boss Rules*: search, *Show in
    AOT* and your own rules / translations (`boss_rules_custom.json`).
- Offline boss database `data/boss_rules.json` with the Italian names and game keys from `Root.wad`. This version
  ships only a curated list of bosses **without rules**: the wiki blocked the automatic download.
- **Mini-Map** moved left of the **Friends list** (270 px from the right edge), with *Mini-Map offset X / Y* in
  Settings → Overlays.
- **Deck**: item cards switched off in the spellbook (red X) are no longer counted (they are shown dimmed); Treasure
  Card names are no longer cut off.

### v1.2.5 (inclusa in v1.3.0, 1 gen 2027)

**IT**
- **Combat Cam fluida a 60 / 90 / 120 Hz** (pagina Camera → Combat Orbit Cam). La vecchia orbita scriveva la camera
  dal ciclo del backend a ~30 Hz irregolari e ogni 1,5 s si fermava a leggere tutta l'interfaccia e la lista delle
  entità per trovare il centro del duello: da lì gli scatti. Ora la lettura del duello (~10 volte al secondo, sola
  lettura) è separata dal movimento della camera, che gira su un thread suo senza mai leggere la memoria. Posizione e
  inquadratura seguono molle smorzate, gli angoli prendono sempre la via più corta (niente salti a ±180°). Il cerchio
  su Radar e Mini-Mappa si aggiorna al massimo 20 volte al secondo.
- **Regia Cinematografica** guidata dai valori reali del duello:
  - scelta carte: orbita lenta con un leggero "respiro" verticale;
  - un mago spende pip: carrellata bassa ed eroica su chi lancia;
  - durante l'incantesimo: gru aerea, traiettoria a S / a otto o passaggio radente, mai uguale due volte di fila;
  - un calo di vita: scatto morbido su chi viene colpito (primo piano sul tuo mago se il colpo è pesante), vibrazione
    proporzionale al danno e breve pausa;
  - vittoria: spirale finale, poi torna la camera normale.
  - Mai sotto il pavimento, mai dentro un mago, mai troppo lontano; rilascio immediato a fine duello, al cambio zona o
    allo spegnimento.
- Nuovi controlli, salvati e applicati subito: **Stile regia** (*Orbita Fluida*, *Regia Cinematografica* predefinita,
  *Azione Estrema*), **Intensità vibrazione** 0–100% (60% predefinito, 0 = spenta), **Fluidità** 60 / 90 / 120 Hz
  (90 predefinito).
- **Mini-Mappa** spostata di altri 70 px a sinistra (**340 px** dal bordo destro): spazio libero rispetto alla Lista
  Amici aperta a ogni risoluzione.
- **Opacità sfondo Mini-Mappa** (0–100%, **predefinita 0%**): a 0% spariscono quadrato, bordo e cerchi, sul gioco
  restano solo i puntini e la N. In Impostazioni → Overlay ci sono i tre controlli live: *Offset X*, *Offset Y*,
  *Opacità sfondo*.
- **Il combattimento non parte più da solo.** Entrando in battaglia senza niente acceso, Erebus non avvia più il bot
  Combattimento e non clicca nulla. La causa era il tasto predefinito del Combattimento, il semplice **9**, letto con
  il gioco in primo piano: ora è **Ctrl+9** (il vecchio 9 non modificato viene spostato una volta, un tasto scelto da
  te resta). Nuova opzione **Impostazioni → Combattimento → Auto-avvia in combattimento** (spenta). I click del
  Combattimento vengono rifiutati quando è spento, aspetta un duello leggibile prima di giocare e l'angolo protetto
  del Negozio di Corone non scende mai sotto 115 × 100 px.
- **`mass clickwindow` di nuovo funzionante** (bot legacy e ShadowLang). Dalle protezioni della 1.2.2, una finestra
  presente ma nascosta su UN solo client generava un errore: il bot legacy si fermava, ShadowLang annullava anche il
  click sugli altri client. Ora ogni client fa da sé e ha la sua riga di log (cliccato / finestra non trovata / click
  rifiutato), il bot prosegue, tra due nodi con lo stesso nome vince quello visibile, i nomi si confrontano ignorando
  maiuscole e spazi e un client bloccato si ferma dopo 10 s. Torna a funzionare anche `click X Y` nei bot legacy.
- **Niente più TP a vuoto.** Il Friend TP (tasto, bot, questing) prova al massimo 3 volte con brevi pause, non riprova
  ciò che non può riuscire (nessun amico online, amico non in lista, click rifiutato) e poi aspetta da 15 a 120 s prima
  di ritentare lo stesso amico, con un errore leggibile. I TP su coordinate rifiutano bersagli non validi (mancanti,
  fuori scala, lo (0, 0, 0) di un client senza missione). La lista Amici online si trova anche sul client italiano.
  **Il tasto Friend TP ora è Ctrl+B** (il vecchio 8 non modificato viene spostato una volta).

**EN**
- **Smooth Combat Cam at 60 / 90 / 120 Hz** (Camera page → Combat Orbit Cam). The old orbit wrote the camera from the
  backend loop at an uneven ~30 Hz and, every 1.5 s, stopped to read the whole UI and entity list to find the duel
  centre: that was the stutter. Now reading the duel (~10 times a second, read only) is separate from moving the
  camera, which runs on its own thread and never reads memory. Position and framing follow damped springs, angles
  always take the short way (no jump at ±180°). The Radar / Mini-Map circle updates at most 20 times a second.
- **Cinematic direction** driven by the real duel values:
  - choosing cards: slow orbit with a soft vertical "breathing";
  - a wizard spends pips: low heroic dolly-in on the caster;
  - during the spell: aerial crane, S / figure-8 path or grazing fly-by, never the same twice in a row;
  - an HP drop: soft whip to whoever is hit (close-up on your wizard for a heavy hit), shake sized by the damage and a
    short pause;
  - victory: closing spiral, then the normal camera comes back.
  - Never under the floor, never inside a wizard, never too far; released at once when the duel ends, on a zone change
    or when switched off.
- New controls, saved and applied live: **Direction style** (*Fluid orbit*, *Cinematic direction* by default,
  *Extreme action*), **Camera shake** 0–100% (60% by default, 0 = off), **Smoothness** 60 / 90 / 120 Hz (90 by
  default).
- **Mini-Map** moved another 70 px left (**340 px** from the right edge): clear air next to the open Friends list at
  any resolution.
- **Mini-Map background opacity** (0–100%, **0% by default**): at 0% the square, border and rings disappear and only
  the dots and N stay over the game. Settings → Overlays has the three live controls: *Offset X*, *Offset Y*,
  *Background opacity*.
- **Combat never starts by itself.** Entering a battle with nothing on, Erebus no longer starts the Combat bot nor
  clicks anything. The cause was the default Combat key, a plain **9**, read while the game is focused: it is now
  **Ctrl+9** (an untouched old 9 is moved once, a key you chose is kept). New **Settings → Combat → Start
  automatically in battle** (off). Combat clicks are refused while it is off, it waits for a readable duel before
  playing and the protected Crown Shop corner never shrinks below 115 × 100 px.
- **`mass clickwindow` works again** (legacy and ShadowLang bots). Since the 1.2.2 click guards, a window that exists
  but is hidden on ONE client raised an error: the legacy bot stopped, ShadowLang also cancelled the click on every
  other client. Now each client is handled on its own with its own log line (clicked / window not found / click
  refused), the bot keeps going, a visible node wins over a hidden one with the same name, names are compared ignoring
  case and spaces and a hung client stops after 10 s. Legacy `click X Y` works again too.
- **No more teleport spam.** Friend TP (hotkey, bots, questing) tries at most 3 times with short pauses, never retries
  what cannot work (no friends online, friend not in the list, click refused), then waits 15 to 120 s before trying the
  same friend again, with a readable error. Coordinate TPs refuse invalid targets (missing, out of range, the
  (0, 0, 0) of a client without a quest). The online friends list is found on the Italian client too. **Friend TP key
  is now Ctrl+B** (an untouched old 8 is moved once).

### v1.3.0: 1 gen 2027

**IT**
- **Avvio rapido (Fast Launcher)** nella pagina Launcher → *Avvio del gioco*: avvia direttamente
  `Bin\WizardGraphicalClient.exe` senza patcher e senza la verifica infinita dei file, con argomenti modificabili
  (predefinito, server italiano: `-L login-it.eu.wizard101.com 12000 -A it`). In Impostazioni → Launcher → *Fast
  Launcher* cambi o ripristini gli argomenti (es. un altro server) e, se la cartella del gioco non viene trovata,
  scegli a mano `WizardGraphicalClient.exe`. Resta il pulsante **Avvio normale (patcher)** per gli aggiornamenti
  ufficiali. Exe mancante, permessi negati e argomenti sbagliati vengono spiegati sotto i pulsanti.
- **Traduzione italiana (.wad) fino ad Ahmarra** (Impostazioni → *Traduzione italiana (.wad)*): *Importa .wad…*
  controlla il file (esiste, non è vuoto, è un archivio KIWAD) e lo salva; *Applica traduzione* fa prima il backup
  del file del gioco (`Data\GameData\Locale_it-Root.wad`) e poi la installa; *Ripristina originale* rimette il gioco
  vanilla con un clic. Con Wizard101 o il patcher aperti non viene scritto nulla; ogni scrittura è atomica e
  verificata. Stato chiaro: *Originale* / *Traduzione IT attiva*. L'avvio normale (patcher) rimette il file ufficiale:
  dopo riapplica la traduzione, oppure usa l'Avvio rapido.
- **Cartella `Documenti\Script`**: trovata anche con OneDrive o nomi utente con spazi / accenti, creata all'avvio e
  riempita con gli script di base **senza mai sovrascrivere i tuoi file**; gli script della vecchia cartella interna
  vengono copiati (non spostati). La pagina Script la mostra in tempo reale, *Importa* salva lì, nuovi pulsanti **Apri
  cartella Script** e **Aggiorna lista**.
- **`loop` di nuovo valido nei bot.** Uno script ShadowLang senza la riga `###shadow_expertmode` veniva mostrato come
  valido ma eseguito dal vecchio parser riga per riga, che leggeva `loop {` come nome di un client (*IndexError*). Ora
  elenco e avvio decidono allo stesso modo. Funzionano anche `LOOP`, la `{` sulla riga dopo, `loop N { … }` e, nei bot
  legacy, `loop [N]` … `endloop` e `break`. Un ciclo "vuoto" non può più bloccare la CPU o riempire il log.
- **Altri fix dei bot:** `mass waitfor…` in ShadowLang controllava solo l'ULTIMO client, ora tutti; Stop non lascia
  attese in sottofondo; `waitfordialog completion` nei bot legacy ora aspetta davvero; un client o comando sconosciuto
  viene segnalato; le righe di log per client di `clickwindow` e dei TP ora arrivano nella console Script.
- **Il tasto Friend TP ora è Ctrl+8** (l'8 o il Ctrl+B della 1.2.5 non modificati vengono spostati una volta).
- **Combat Cam: ogni incantesimo di tutti.** Prima reagiva solo al calo dei pip e solo al primo lancio di ogni lettura:
  lame, scudi, trappole, bacchetta e attacchi base degli NPC (0 pip) non venivano mai visti. Ora legge anche effetti
  appesi e aure di ogni mago / NPC, stordimento, posto nel cerchio e bolle: ogni lancio ha la sua inquadratura sul
  lanciatore e poi sul bersaglio (colpo singolo, panoramica su tutti per un AoE, inquadratura sul beneficiario per
  lame / scudi / cure). I lanci arrivati insieme vanno in coda, non si perdono, e il rilevamento si riarma sempre.
- **Regia varia**: in pianificazione si alternano carrellata laterale, ripresa bassa eroica, campo lungo diagonale,
  campo-controcampo e zoom sul tuo mago nel turno critico, con transizioni morbide.
- **Niente più scatti**: la posa viene scritta ad almeno 240 Hz, i maghi vicini fanno alzare la camera con una curva
  morbida invece di spingerla di lato, i dati nuovi spostano solo il bersaglio della camera, attesa precisa con spin.
- **Scritte a schermo pulite**: HUD e Mini-Mappa ripuliscono tutto prima di ridisegnare; il banner Boss Rules sostituisce
  il precedente, sfuma e si chiude da solo a fine duello.
- **Finestra compatta (~1000x650)**: nel Launcher la lista CLIENT mostra sempre almeno 2 client interi e l'Account
  Manager vuoto è un riquadro piccolo; nella pagina Script tabella, anteprima (6 righe intere) e console sono in un
  divisore ridimensionabile, la casella *Mostra non riconosciuti / non validi* è allineata ai pulsanti; le pagine
  scorrono invece di tagliare. La barra Client / Zona / Posizione / Orientamento è più sottile (una riga quando c'è
  spazio o con la finestra bassa, testo completo nel tooltip).
- **Testi Script corretti**: sottotitolo e banner parlano di `Documenti\Script` e il numero è quello delle righe
  mostrate (`Trovati 3 script: 3 in Documenti\Script`).
- **Barra in alto chiara**: `Missioni 9/12 · Mondo 84/109` invece di `Z 9/12 · M 84/109` (sono contatori di missioni,
  non il numero della zona; spiegazione nel tooltip); dentro un interno si vede `Dark Water Trench (Skall of War)`.
- **Combat Cam / Orbita Fluida segue i lanci** (opzione *Segui i lanci*, attiva di default): su chi lancia, poi sul
  bersaglio, poi rientro morbido nell'orbita; un impatto visto subito aspetta che chi lancia sia inquadrato e il beat
  dura almeno 3 s. Nel log, per ogni duello, quali segnali (offset) non funzionano sul client e il riepilogo dei lanci.
- **4 script multibox** in `Documenti\Script` (2-4 account, commentati in italiano): dialoghi quest in sincrono,
  ingresso dungeon, sincronia fine battaglia, farm boss in `loop { }`.
- **Variabili ShadowLang**: `sleep Pausa` fermava lo script (*could not convert string to float: 'Pausa'*). Ora
  `sleep`, `sendkey`, `usepotion` e `teleport pN` accettano una variabile `setvar` scritta `$Pausa` (forma
  consigliata) o `Pausa`; un nome sconosciuto dà un errore chiaro. `setvar X = True` vale davvero True;
  `usepotion Vita, 20` con una variabile come primo numero ora legge anche il secondo.
- **Attese degli script corrette**: `waitforzonechange completion` aspetta già inizio e fine del cambio zona (prima
  la riga in più aspettava un *secondo* cambio zona e lo script si fermava nel dungeon); la fine battaglia si aspetta
  con `while any incombat`, che non si blocca se un client non entra in battaglia. Corretti anche
  `dungeon_farmer.txt`, `multiclient_sync_follow.txt` e `template_dg_loop.txt`.
- **Friend TP (Ctrl+8)**: la lista amici online veniva letta appena aperta, ancora vuota → falso *No friends online*
  e 15 s di attesa. Ora aspetta che la lista si riempia, cerca p1 per **nome** e poi per icona 1/50, spiega cosa
  manca e una seconda pressione riprova dopo 3 s.
- **Ctrl+9 (Combat)**: il log dice ora perché un tasto rapido premuto non è arrivato (tasto 9 del tastierino invece
  della riga dei numeri, finestra di gioco non in primo piano, combinazione presa da un altro programma).

**EN**
- **Fast launch (Fast Launcher)** on the Launcher page → *Start the game*: starts `Bin\WizardGraphicalClient.exe`
  directly, without the patcher and its endless file check, with editable arguments (default, Italian server:
  `-L login-it.eu.wizard101.com 12000 -A it`). Settings → Launcher → *Fast Launcher* changes or resets the arguments
  (e.g. another server) and lets you pick `WizardGraphicalClient.exe` by hand when the game folder is not found.
  **Normal launch (patcher)** stays for official updates. A missing exe, refused permissions and bad arguments are
  explained under the buttons.
- **Italian translation (.wad) up to Ahmarra** (Settings → *Italian translation (.wad)*): *Import .wad…* checks the file
  (exists, not empty, KIWAD archive) and stores it; *Apply translation* backs up the game's file first
  (`Data\GameData\Locale_it-Root.wad`) and installs it; *Restore original* brings the vanilla game back in one click.
  Nothing is written while Wizard101 or its patcher is open; every write is atomic and verified. Clear status:
  *Original* / *Italian translation active*. The normal launch (patcher) puts the official file back: re-apply
  afterwards, or use Fast launch.
- **`Documents\Script` folder**: found even with OneDrive or user names with spaces / accents, created at start-up and
  seeded with the base scripts **without ever overwriting your files**; scripts of the old internal folder are copied
  (not moved). The Scripts page shows it live, *Import* saves there, new **Open Script folder** and **Refresh list**
  buttons.
- **`loop` valid again in bots.** A ShadowLang script without the `###shadow_expertmode` line was listed as valid but
  run by the old line parser, which read `loop {` as a client name (*IndexError*). The list and the runner now decide
  the same way. `LOOP`, the `{` on the next line, `loop N { … }` and, in legacy bots, `loop [N]` … `endloop` and
  `break` work too. An "empty" loop can no longer hog the CPU or flood the log.
- **More bot fixes:** ShadowLang `mass waitfor…` only checked the LAST client, now every one; Stop leaves no background
  waits; legacy `waitfordialog completion` really waits now; an unknown client or command is reported; the per-client
  `clickwindow` and TP log lines now reach the Scripts console.
- **Friend TP key is now Ctrl+8** (an untouched 8 or the untouched 1.2.5 Ctrl+B is moved once).
- **Combat Cam: every spell of everyone.** It used to react only to pips going down, and only to the first cast of a
  poll: blades, shields, traps, wands and NPC basic attacks (0 pips) were never seen. It now also reads every
  duelist's hanging effects and auras, stun, seat and bubbles: each cast gets a shot on the caster, then on the target
  (single hit, pan over everyone for an AoE, beneficiary shot for blades / shields / heals). Casts arriving together are
  queued, never lost, and detection always re-arms.
- **Varied direction**: planning alternates a lateral dolly, a low heroic shot, a diagonal wide shot, shot / reverse
  shot and a zoom on your wizard on a critical turn, with soft transitions.
- **No more stutter**: the pose is written at 240 Hz or more, close duelists lift the camera on a smooth curve instead
  of pushing it sideways, new data only moves the camera's target, precise spin wait.
- **Clean on-screen texts**: HUD and Mini-Map wipe everything before redrawing; the Boss Rules banner replaces the old
  one, fades out and closes by itself when the duel ends.
- **Compact window (~1000x650)**: the Launcher CLIENTS list always shows at least 2 whole clients and an empty Account
  Manager is a small box; on the Scripts page table, preview (6 whole lines) and console sit in a resizable splitter,
  the *Show unrecognized / invalid* checkbox is aligned with the buttons; pages scroll instead of cutting. The
  Client / Zone / Position / Orientation strip is slimmer (one row when it fits or on a low window, full text in the
  tooltip).
- **Scripts texts fixed**: subtitle and banner name `Documents\Script` and the number is the rows shown
  (`Found 3 script(s): 3 in Documents\Script`).
- **Clear top bar**: `Quests 9/12 · World 84/109` instead of `Z 9/12 · W 84/109` (quest counters, not a zone number;
  explained in the tooltip); inside an interior it shows `Dark Water Trench (Skall of War)`.
- **Combat Cam / Fluid orbit follows the casts** (*Follow casts*, on by default): caster, then target, then a soft glide
  back into the orbit; an impact seen at once waits until the caster was framed and a beat lasts at least 3 s. The log
  says, per duel, which signals (offsets) do not work on the client and how the casts were found.
- **4 multibox scripts** in `Documents\Script` (2-4 accounts, Italian comments): synced quest dialogs, dungeon entry,
  end-of-battle sync, boss farm in `loop { }`.
- **ShadowLang variables**: `sleep Pausa` stopped the script (*could not convert string to float: 'Pausa'*). `sleep`,
  `sendkey`, `usepotion` and `teleport pN` now take a `setvar` variable written `$Pausa` (recommended) or `Pausa`; an
  unknown name gives a clear error. `setvar X = True` is really True; `usepotion Health, 20` with a variable first
  now reads the second number too.
- **Script waits fixed**: `waitforzonechange completion` already waits for the start and the end of the zone change
  (the extra line waited for a *second* zone change and the script stalled in the dungeon); the end of a battle is
  awaited with `while any incombat`, which does not stall when a client never joins. `dungeon_farmer.txt`,
  `multiclient_sync_follow.txt` and `template_dg_loop.txt` fixed too.
- **Friend TP (Ctrl+8)**: the online friends list was read right after opening, still empty -> false *No friends
  online* and a 15 s wait. It now waits for the list, looks for p1 by **name** then by friend icon 1/50, says what is
  missing, and a second press retries after 3 s.
- **Ctrl+9 (Combat)**: the log now says why a pressed hotkey did not arrive (keypad 9 instead of the number row, game
  window not in front, combination taken by another program).
