# pcapp's attach contract (version 1)

The builder's server (SF3Sync `tools/builder/server.py`) and SF3PC's `pcapp` (this folder) meet here and nowhere else. The
design it comes from: SF3PC WorkingFiles `onescreen/PC_PARTS.md` section 3, agreed by both sessions (D1-D8). Changes to this
file are announced to the decomp session; a change the other side must follow raises the version (rule 2).

## 1. Finding and attaching

```python
import os, sys
folder = os.environ.get('SF3PC_INSTALLER')          # the bundle's installer\, or a checkout's tools/installer
if folder:
    sys.path.insert(0, folder)
    import pcapp                                      # any exception: the PC is not available (bui1's toast)
    try:
        PC = pcapp.attach(ctx)                        # once, at the server's start
    except pcapp.Refused as ex:
        PC_MESSAGE = str(ex)                          # a sentence for the page (the PC cards say it)
```

The setup bundle's `sf3pc-launcher.exe` and `sf3pc-setup.cmd` start `installer\front.py`. It sets `SF3PC_INSTALLER` (its own
folder) and the environment below, then runs the export's `tools/builder/server.py` in its own process, so the attach
above happens at that server's start (SF3PC docs/INSTALL.md, "The front door", 11 Dec 2026).

- `pcapp.CONTRACT_VERSION`: the version this pcapp speaks (1).
- `pcapp.KNOWN_VERSIONS`: the `ctx.version` values it takes (`(1,)`).
- `pcapp.Refused` (a `RuntimeError`): attach refuses the ctx. Its text says what to do. It is raised when:
  - `ctx.version` is missing or not in `KNOWN_VERSIONS`;
  - a required ctx field is missing.

## 2. The version rule (D1)

- `ctx.version` is an int, 1 today.
- **Raises the version:** a change one side must follow:
  - a ctx field's meaning or call shape;
  - an out key's signature;
  - a route's method or body.
- **Does not raise it:** an optional ctx field, a new out key, a new route, a new field in an answer.
- SF3PC's pin (decomp.lock) moves only to a decomp commit whose `ctx.version` this pcapp knows.

## 3. ctx (in)

An object with attributes (e.g. `types.SimpleNamespace`) or a dict with the same keys.

| Field | Type | What pcapp uses |
|---|---|---|
| `version` | int | Rule 2 |
| `catalog` | the builder's `catalog` module | `plan(cat, sel, env)`, `SLOT_NAMES`, `BUILD_DATA_SWITCHES` (else `BUILD_STEP_SWITCHES`). Its folder is the builder's: pcapp takes `recipes` and `discs` from there (`sys.modules` if loaded from that folder) |
| `get_catalog` | `server.get_catalog()` → the catalog object | Every catalog read. pcapp calls it outside its PC scope (section 6) |
| `make_plan` | `server.make_plan(selection, settings=None)` → plan dict | Only before the first install: the PC's plan of the page's own discs |
| `RUNNER` | `server.RUNNER` (`jobs.Runner`) | `start(title, fn)`, `busy()`, `job`, `snapshot(since)`. pcapp takes `Failed` and `Cancelled` from the module of `type(RUNNER)` |
| `wording` | the `wording` module | `load()`, `t()`. pcapp wraps `wording.load` once (section 6) |
| `renames` | the `renames` module | `table(plan, discs)`, `plan_names(plan)`, `ITEM`. pcapp wraps `renames.info` and `renames.casts` once (section 6) |
| `app_paths` | the `app_paths` module | `DATA_DIR` (pcapp's own file there: section 7), `load_settings()` (`show_developer`: D5; `selection`) |
| `token` | str, **optional** | The per-run token (D2): when set, pcapp refuses a POST without it (section 5) |
| `shutdown` | callable, **optional** | `/api/pc/quit` calls it to end the server. Without it: `_thread.interrupt_main()`, so `serve_forever()` in the main thread ends with `KeyboardInterrupt` and `main()` returns as on Ctrl+C |
| `request_quit` | callable, **optional** (the decomp's pgm5, 11 Dec 2026) | `request_quit(force=False)`: the server's own quit, which returns False and does nothing while a job runs. `/api/pc/quit` calls it when the ctx has it, else `shutdown`. It is the function of the server run as a script: pcapp never imports `server` (that would load a second copy) |

## 4. out (what `attach` returns): a dict with exactly these keys

| Key | Signature | The builder calls it |
|---|---|---|
| `routes` | `{path: handler}`; `handler(method, body, query, headers)` → `(status, answer)` | For every request under `/api/pc/` (section 5) |
| `plan` | `plan(p, cat, selection)` → the PC plan (dict) | `/api/plan` with `platform: 'pc'`. `p` may be `None` (pcapp plans the selection itself: rule below) |
| `state` | `state(st)` → dict | `/api/state`: `st['platforms']['pc'] = state(st)`. It doesn't change `st` |
| `wording` | `wording()` → `{'file', 'over', 'own'}` | `/api/wording` (section 8) |
| `names` | `names(selection)` → Rename characters' table (`renames.table`'s shape) | `/api/rename` with `platform: 'pc'` |
| `save_selection` | `save_selection(sel)` → `{'profile': id or None, 'selection': sel}` | `/api/settings` with `platform: 'pc'` and a `selection`. The builder saves the other keys itself, but not `selection` |
| `pick` | `pick(kind='folder', start='', title='')` → path str (`''`: cancelled) | `/api/pick`, when `pickers.pick` raises `RuntimeError` (no tkinter: D3). Its own `RuntimeError`: no dialog either. Kinds: `folder`, `disc`, `file`, `exe` |
| `static` | str: a folder | Served read only at `/pc/<path>`, as the builder serves `/static/`. The page imports `/pc/js/main.js` (section 9). `manifest.json` there is `{"contract": 1, "module": "js/main.js", "mounts": {mount point: module path under /pc/}}` |

**The plan rule.**
- With an install, pcapp plans the selection itself (PC_PARTS 1d, D7). Its input:
  - the install record's discs and translation;
  - the Saturn-only items left out;
  - each film's original form;
  - target `emulator` ("This PC");
  - `include_planned` = the page's Developer Template box (`show_developer`, D5).
- Before an install, the plan is `make_plan` of that same PC selection, with the page's own discs.
- Either way, pcapp then adds its PC layer:
  - the Saturn budgets and verdicts go under `saturn`;
  - `limits` keeps the PC's own;
  - `reasons` and `can_build` say whether Launch can run;
  - it adds `launch: {ok, reasons}`, `profile_data` and `unavailable`;
  - it adds `classes` (IA2): `{switches: {switch: class}, items: {item: class}, free: ['On load', 'Live']}`, or `null`
    when the program can't list its switches.
    - The classes are the program's own (`--list-switches`): `Live`, `On load`, `New game`.
    - An item's class is that of its strictest switch.
    - A loaded profile changes `free` mods at any time. Changing any other mod keeps the New game warning (L7 (a)).
  - it adds `switch_classes` (phase 3): `classes.switches` again (`{switch: class}`, the program's names) or `null`. The
    page's Config reads this name for its in-game flag on PC (a row is in the PC's in-game menu when a switch of it is
    `Live` or `On load`). A new field, so no version change.
- Fields the builder adds later (e.g. `planned_held`) pass through unchanged.
- **D5 (b), the Developer Template box off.**
  - The planned Core, locked and template items that the install's banks already hold count as present, because setup
    built them. "Already hold" means they are on in setup's plan of the banks template, and their own switches are in the
    install's list.
  - The plan lists them in `planned_in_install` (with an info issue), and Launch can run.
  - A planned mod ticked by hand is held back (the owner's U1). It is listed in `planned_held`, as on the builder's page.
  - A planned item the banks don't hold keeps the builder's refusal and its reason.
  - With the box on, the hand-tickable planned mods are in too (D5).
- `p` (the builder's own plan) is not used. **Recommendation:** on PC the builder passes `p=None` and skips its own plan.
- **Editions on PC (ED1, phase 3).** A profile's template may be the Base Edition, the Definitive Edition or a preset of one
  (Enhanced is the Definitive's: `preset_of`). Its edition is the template's base. An install is made for one edition (its
  banks' template, `install.banks_template`); a profile of the other edition can't launch there (`launch.reasons`: install
  again for that edition in the Install step). Every edition keeps every step (the owner, 11 Dec 2026: presets preselect and
  signpost, never hide a step or lock a choice): Base starts with no mods chosen, and a Base profile may turn mods on.

**state(st)** returns:

```
{available: true, version: 1, installed, install (folder or null), profile {id, name} or null,
 target {id: 'emulator', name, text}, install_time, update}
```

- `installed` (IA5): `true` or `false`. The page shows the small Launch button (`step.launch`) while it is true.
- `install_time` (OS3): `{switches, items: [{id, name, switches}], install: {switch: value or null} or null}`.
  - It lists the mods whose switches the install's banks step makes files for, so they must be set at install time.
- `update` (IA1, IA4): `{needed, discs {slot: {page, install}}, translation {page, install, why} or null}`, or `null`
  with no install.
  - It compares the page's disc fields and translation folder (`st['settings']`, the same fields on both platforms)
    with the install's.
  - `why` is `path` (another folder), or `newer` (files in the install's folder changed after its record).
  - When `needed`, the Install step offers Update and Launch reads "Update and Launch".
  - Update (`POST /api/pc/update` with the page's discs and translation) compares the translation's files by their
    contents and makes again what depends on them.
- The whole PC state is `GET /api/pc/state`.

## 5. Routes, the token, errors

The builder's own `local()` check (Host, Origin, a JSON body on POST) runs first, as for its other calls. Then:

```python
h = PC['routes'].get(path)
if h is None: return self.send(404, {'error': 'not found'})
status, answer = h(method, body_or_None, parse_qs(query), self.headers)
return self.send(status, answer)
```

- **method:** `'GET'` or `'POST'`.
- **body:** the parsed JSON (`None` for a GET).
- **query:** `parse_qs`'s dict, or a plain `{k: v}`.
- **headers:** anything with `.get(name)` (`self.headers` is case-insensitive).
- **The token (D2):**
  - The merged server makes one token per run and puts it in `index.html`, as `<meta name="sf3-token" content="...">`.
  - `api.js` sends it as the header `X-SF3-Token` on every POST.
  - The server checks it on every POST (its own and `/api/pc/*`) and passes it as `ctx.token`.
  - With `ctx.token` set, pcapp's handlers check it again: a POST without it gets 403.
  - GETs need no token. They change nothing.
- **Answers:** JSON.
  - A refusal is `{'error': sentence}` with status 400 (the body wasn't understood), 403 (token), 405 (method), 409 (refused, with the reason: busy, no install yet, a bad folder...) or 500.
  - The page shows `error` as it is.
- **Long runs:** they answer `{job: <RUNNER snapshot>}`. The page follows them on the builder's `/api/job` and `/api/job/cancel`.
  - One RUNNER, so one job at a time: an install, update, check, identify, saves import, Launch or a Saturn build.
  - Busy: 409.
  - An sf3install run's `job.result`: `{kind, step, progress {step, done, total, text}, discs [], saves [], problems [], facts {}, rc}`.
    - `damaged` for verify;
    - `install` and `profile` once an install has finished.

| Route | Method | In | Out |
|---|---|---|---|
| `/api/pc/state` | GET | | `{available, version, installed, install {folder, kind, portable, slots, banks_template, program, record} or null, profile, profiles, usual_saves, discs, patch, install_time, update, target, data {app, profiles, installer, copies}, selection, defaults {portable, per_user}, slots {ready, banks}}`. `update` (IA1, IA4): `{needed, discs {slot: {page, install}}, translation {page, install, why: path or newer} or null}` for the scenarios setup installs (`slots.ready`). `data.installer` (11 Dec 2026): the folder pcapp was loaded from; the front door tells its own app from another setup folder's by it |
| `/api/pc/identify` | POST | `{file}` or `{folder}` | `{started, count, missing?, job}`; `job.result.discs`: one per image |
| `/api/pc/patch` | POST | `{path}` | `{state, path, items, found}` |
| `/api/pc/existing` | POST | `{folder}` | `{found, readable, kind, steps, unfinished, missing, running, ...}` |
| `/api/pc/space` | POST | `{path, check}` | `{free, on, problem}` |
| `/api/pc/install` | POST | `{folder, kind, discs {slot: path}, linked {slot: path}, translation, shortcuts [desktop, startmenu], pointer, no_default, set_default, import_saves [], saves, template}` | `{job}`. When it ends well, it is the app's install and its first profile holds the PC selection (D4). `template` (ED1, phase 3): the template chosen on the cards; the install is made for its edition (a preset's base; `sf3install install --template`). Not a template: 400. With Scenarios 1-3, an edition this setup can't build banks for (`/api/pc/edition`): 409 with the reason. Without `template`, the Definitive, as before |
| `/api/pc/edition` | GET | `?template=` | `{template, name, problem}` (ED1, phase 3): the edition an install for that template is made for (a preset's base), and why this setup can't make its banks (`''`: it can): the template must be in the SF3Sync version setup installs from, and a layout record of its banks must be among the bundle's (a player's PC has no compiler for the normal build) |
| `/api/pc/update` | POST | `{folder?, discs?, linked?, translation?}` | `{job}` (`sf3install upgrade`) |
| `/api/pc/verify` | POST | `{folder?, deep}` | `{job}`; `job.result.damaged`: `[{state: missing or changed, file}]`, `job.result.ok` |
| `/api/pc/shortcut` | POST | `{folder?, places [desktop, startmenu]}` | `{ok, lines}` |
| `/api/pc/saves` | POST | `{action: plan or import, from [], saves?, to?, replace_names []}` | `{job}`; `job.result.saves` / `problems` |
| `/api/pc/open-install` | POST | `{folder}` | the new `/api/pc/state` |
| `/api/pc/profiles` | GET | | `{profiles, current}` |
| `/api/pc/profile` | GET | `?id=` | the profile |
| `/api/pc/profile` | POST | `{action: new, import, use, rename, saves, share, save, delete; id, name, saves, file, selection}` | the profile, the shared file, or `{deleted}` |
| `/api/pc/profile-copy` | GET | | `{name, folder}` (CF2): the name the next dated copy takes (`YYYY-MM-DD HH.MM.json`, then ` (2)` ...) and the folder it goes in |
| `/api/pc/profile-copy` | POST | `{file, as?, name?}` | `{name, folder, profile}`. `file` (the page's choice, as Export Selection writes it) is kept as `as`, the name the player was shown, never over another file (taken: the next free name). `name`, when given, names the profile in use; before the first install it is kept for the install's first profile. 409: `file` is no selection |
| `/api/pc/launch` | POST | `{selection?}` | `{ok, job, command, switches}` or `{ok: false, reasons}` |
| `/api/pc/last` | GET | `?profile=` | `{profile, switches {name: value} or null, when, job {status, ended, title} or null}` |
| `/api/pc/switches` | GET | | `{available, switches {name: {name, default, fixed, class}}}` |
| `/api/pc/config` | GET | | `{files {settings}, exists, installed, developer, busy, rows [{key, pc_key, cat, group, t, n, range, d, pc_values, pc_scale, status, planned, usable, why}], values {row key: the page's value}, ini {pc_key: the file's text or null}}` |
| `/api/pc/config` | POST | `{row key or pc_key: the page's value, ...}` | `{ok, written {pc_key: ini text}, values {row key: value}}`. 409: nothing installed, a job running (the game writes the file as it closes), a key that is no PC row, a row In development with Developer Template off, a row with no `pc_key`, a value the row doesn't take. Nothing is written unless every key is right |
| `/api/pc/log` | GET | `?file=&lines=` | `{folder, files [{name, bytes, modified}], job_log_file, file? {name, lines}}` |
| `/api/pc/quit` | POST | | `{}`. Refused while a job runs. It writes the direct start (sf3pc.ini), then ends the server |

**`/api/pc/launch`'s program** runs with `SF3PC_FRONT=1` added to its environment (r2pc, 11 Dec 2026): the program brings
its window to the front when it first shows (`runtime/app/README.md` "The window in front at Launch"). Without it Windows'
foreground lock left the window behind the page that got the click. A variable, not an option: an older program (a
portable install's own) ignores it.

**`/api/pc/config` (phase 2).** The rows are the builder's `data/config_rows.json` (its `catalog.CONFIG_FILE`): the rows
with `pc_only`, in the file's order. pcapp keeps no list of its own; a builder without the file has no PC rows (`rows: []`,
every key refused). `sf3pc.ini` beside the program is the source of truth for them: machine settings, not a profile's.
- A row's value is the page's: a list's choice number, a toggle's `true` or `false`, a slider's number.
- **List and toggle rows** name the ini value of each choice in `pc_values` (a toggle: `[off, on]`). Read: the entry the
  ini text equals (numbers by value: `"0.0"` is `"0"`); an entry `"@key"` stands for any other value. Write: the entry,
  where `"@key"` writes that key's value (the same request's, else the ini's, else its row's default). So CRT on
  (`["0", "@video.crt_level"]`) writes the CRT Strength value.
- **A key an `"@key"` entry names** is followed: writing `video.crt_level` while CRT reads as on writes `video.crt` too,
  as the program's F6 / F7 do.
- **Slider rows:** the ini holds the value divided by `pc_scale` (`crt_str`: 0-1 in the ini, % in the row).
- **Not in the ini yet** (`null` in `ini`): the row's default `d`.
- **In development** (`status: planned`, or `pc_later`): refused unless Developer Template (`show_developer`) is on (U1).
- **No `pc_key`** (Text Font, the In development rows with no key in the program yet): never written here; the page keeps
  their values in the choice's `config_values`.
- `audio.fast_forward` is written though SF3PC main doesn't read it yet: the program keeps keys it doesn't know and never
  reads them (`Ini::load`), and `ini_update` keeps every other line.

The change from phase 1's own list was announced, not versioned: nothing called the route then.

**Before an install:**
- `profiles`, `profile`, `launch`, `last` and `config` (POST) answer 409, saying nothing is installed yet.
- `update`, `verify` and `shortcut` need their `folder` given; `saves` needs its `saves` folder given. With an install, these
  default to the install's own and the profile's.
- The other routes work the same either way.

## 6. What pcapp wraps in the builder's process

The PC's words and the PC's Rename readers apply only inside pcapp's own calls. Those are:
- its routes;
- the `plan`, `names` and `save_selection` hooks;
- the jobs it starts.

It does this in that thread only (`pcapp.core.pc_scope`, a `threading.local`):
- `wording.load` gives the builder's map with the PC's `launcher.over.*` texts in place;
- `renames.info` and `renames.casts` read the install's files.

Outside that scope both are the builder's own. So:
- **The builder** calls `wording.load()` and `renames.info(...)` through their modules, as it does today. It never keeps a reference taken before attach.
- **The catalog** caches texts when it loads. pcapp therefore always calls `get_catalog()` outside its scope, so the cached catalog holds the builder's own words.
- **The PC's item texts** in the catalog (`launcher.over.item.*`) reach the page through the wording overlay (section 8), not through the catalog.

## 7. The data folders (D4)

- **The builder's `app_paths.DATA_DIR`:** the setup's front door (`front.py`) sets `SF3SYNC_BUILDER_DATA` to
  `%APPDATA%\SF3Sync\SF3PC\builder` (per user, beside SF3PC's own user data) unless it is set already. It holds:
  - the builder's `settings.json` (the Saturn's discs, output folder, emulator; `show_developer`; `platform`). The front door
    writes only its `platform` key, only at a first start with none saved, and only for a builder without `--platform`
    (it preselects PC; a saved platform is never changed);
  - `mods\` and `art\`. At each start the front door copies the setup's own `art\` (a bundle made with the owner's art,
    `bundle.py --art`) into this `art\`: each file missing or differing; the folder's other files are never changed or
    deleted (SF3PC docs/INSTALL.md, "The art", 11 Dec 2026);
  - pcapp's `pcapp.json`: `{format: 1, install, selection, profile_name}`, which is:
    - the install the app uses;
    - the PC selection kept before the first install, and the name given to it on the Config page (`profile_name`);
  - `profile-copies\`: the dated copies made before the first install (CF2).
- **Once installed:** the PC's profiles, `launcher.json` and `launch\` are in `INSTALL\launcher`, as today's launcher keeps them. A portable install moves with its profiles.
  - `profile-copies\` beside `profiles\` holds the dated copies the Config page's Next makes (CF2). Each is a selection file with the profile's name: Import Selection on the Config page puts it back into the profile in use, Load a profile file on Profiles makes a new profile of it. Nothing deletes them.
- **At attach**, pcapp's install is:
  - `pcapp.json`'s, when it is complete;
  - else setup's default (the portable folder beside the bundle, else the install pointer's).

## 8. Wording (D6)

`wording()` returns:

```
{'file': <SF3PC's gui/text/wording.xlsx>, 'over': {builder key: PC text}, 'own': {key: text}}
```

It reads the file again when it changes.
- **over:** the `launcher.over.<builder key>` rows, keyed by the builder key. When `platform` is `'pc'`, the page's `t(key)` looks here first.
- **own:** the PC's own keys (`launcher.*` and `pcapp.*`). Their names never clash with the builder's.
- **Not in `own`:** setup's `ui.*` and `msg.*` keys, which do clash. The Install step (phase 2) has its own `pcapp.install.*` keys.
- **The job chip** (14 Dec 2026): the page's chip (SF3Sync `static/js/main.js` jobChip) takes a job's own words from its
  `result.chip`, `{running, done, stopped, failed}` as wording keys, and the builder's words when a job has none. pcapp's jobs
  set it: the game `launcher.chip.*` (core.py `GAME_CHIP`), the installer's jobs `pcapp.chip.<kind>` while they run and
  `pcapp.job.done` / `cancelled` / `failed` after (app.py `CHIP_RUNNING`, `CHIP_END`). An `over` row would rename the chip for
  every job, which is why the builder's `ui.app.build*` keys have none.
- **The builder's `/api/wording` answer** (one-app-1a): the builder's map with `own` merged in, and `over` as a top-level
  `over` object. The page applies `over` only while `platform` is `pc`, so `t()` switches with no second call.

## 9. The page modules (phase 2)

`static/js/main.js` exports `version` (1) and `mount(point, element, ctx)` (the decomp's BUILDER_GUIDE "The PC page
modules"). The modules import the page's own `/static/js/` modules by their URLs (`api.js` `get`, `post`, `pick`; `store.js`;
`dom.js`; `wording.js`; `build/log.js` `watchJob`; `router.js`; `platform.js`), the instances the page itself runs, so every
POST carries the page's token and a pcapp job is the page's job (its log and job chip follow it).

| Point | Module | What it draws |
|---|---|---|
| `tab.install` | `install.js` | (the Build tab's fifth step since 19 Dec 2026, a tab of its own before) Before an install: the Link step's discs and translation, the edition (ED1: the cards' template's base, sent as `template`), the folder (portable or per user) with its room, Install. With one: what it was made from against the page's discs (`update`) with Update, Check files and Repair, saves brought in, shortcuts, another install to open; when the cards' edition is not the install's, a warning and Install again for it (over this install or into another folder). The step and progress of the job |
| `tab.profiles` | `profiles.js` | The profiles (use, new, rename, copy, saves folder, save as a file, load a file, delete); the mods of the one in use by class (IA2: `plan.classes`, Live and On load change freely, New game keeps the L7 warning) |
| `header.profile` | `profiles.js` | The profile in use (a click opens Profiles) |
| `link.disc-detail` | `disc.js` | What the install holds for the slot; "Will be updated" when `update.discs[slot]` is there |
| `build.launch` | `launch.js` | The profile Launch starts (IA3: picking one puts its choices in the page), Launch or "Update and Launch" (`update.needed`) through `ctx.clearToBuild()` and `ctx.confirmBuild(plan)`; before an install, Install first |
| `step.launch` | `launch.js` | (phase 3, OS1R A) A small Launch beside Previous / Next on every step (an icon and a short word; the profile, the update first or why it can't start in its tip). The page shows the point while PC is chosen and installed; its ctx has no `clearToBuild` or `confirmBuild`, so pcapp imports the page's own (`/static/js/build/pause.js`, `/static/js/build/confirm.js`). Both Launch buttons run one function, `launchFlow(ctx)` |
| `confirm.rows` | `launch.js` | Runs on (this PC), the profile, its saves folder, the profile data, Update first, the New game warning |
| `config.pc` | `config.js` | The PC rows of a group, in the page's Config markup (its concept B look or the plain one), read and written through `/api/pc/config`; a click on a row moves the page's cursor to it (`ctx.select`), so the window under the list tells about it; a group whose PC rows have no `pc_key` and are not In development (Text Font) is left to the page |
| `config.next` | `next.js` | (CF2, 12 Dec 2026) Next on the Config tab: asks whether the choice is right and what the profile should be called, keeps the dated copy (`/api/pc/profile-copy`), goes back to Build |

**A PC profile's choices in the page (IA3).** The page holds one selection. When PC is chosen, the profile in use's
selection (before an install: `pcapp.json`'s, when there is one) is put in the page with the page's own `store.load`;
when the Saturn is chosen again, the Saturn's choice as it stood before is put back. Using another profile (Profiles, Launch)
puts its selection in the page.

All their words are `pcapp.*` and `launcher.*` keys of SF3PC's wording.xlsx (`gui/server.py check` reads the modules); the
Config rows' labels, helps and choices are the page's.
