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
| `static` | str: a folder | Served read only at `/pc/<path>`, as the builder serves `/static/`. `manifest.json` there is `{"contract": 1, "mounts": {}}`; phase 2 fills `mounts` with `{mount point: module path under /pc/}` |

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

**state(st)** returns:

```
{available: true, version: 1, installed, install (folder or null), profile {id, name} or null,
 target {id: 'emulator', name, text}, install_time, update}
```

- `installed` (IA5): `true` or `false`. While it is false, the page sends a PC card's Next to the Install tab.
- `install_time` (OS3): `{switches, items: [{id, name, switches}], install: {switch: value or null} or null}`.
  - It lists the mods whose switches the install's banks step makes files for, so they must be set at install time.
- `update` (IA1, IA4): `{needed, discs {slot: {page, install}}, translation {page, install, why} or null}`, or `null`
  with no install.
  - It compares the page's disc fields and translation folder (`st['settings']`, the same fields on both platforms)
    with the install's.
  - `why` is `path` (another folder), or `newer` (files in the install's folder changed after its record).
  - When `needed`, the Install tab offers Update and Launch reads "Update and Launch".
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
| `/api/pc/state` | GET | | `{available, version, installed, install {folder, kind, portable, slots, banks_template, program, record} or null, profile, profiles, usual_saves, discs, patch, install_time, update, target, data {app, profiles}, selection}` |
| `/api/pc/identify` | POST | `{file}` or `{folder}` | `{started, count, missing?, job}`; `job.result.discs`: one per image |
| `/api/pc/patch` | POST | `{path}` | `{state, path, items, found}` |
| `/api/pc/existing` | POST | `{folder}` | `{found, readable, kind, steps, unfinished, missing, running, ...}` |
| `/api/pc/space` | POST | `{path, check}` | `{free, on, problem}` |
| `/api/pc/install` | POST | `{folder, kind, discs {slot: path}, linked {slot: path}, translation, shortcuts [desktop, startmenu], pointer, no_default, set_default, import_saves [], saves}` | `{job}`. When it ends well, it is the app's install and its first profile holds the PC selection (D4) |
| `/api/pc/update` | POST | `{folder?, discs?, linked?, translation?}` | `{job}` (`sf3install upgrade`) |
| `/api/pc/verify` | POST | `{folder?, deep}` | `{job}`; `job.result.damaged`: `[{state: missing or changed, file}]`, `job.result.ok` |
| `/api/pc/shortcut` | POST | `{folder?, places [desktop, startmenu]}` | `{ok, lines}` |
| `/api/pc/saves` | POST | `{action: plan or import, from [], saves?, to?, replace_names []}` | `{job}`; `job.result.saves` / `problems` |
| `/api/pc/open-install` | POST | `{folder}` | the new `/api/pc/state` |
| `/api/pc/profiles` | GET | | `{profiles, current}` |
| `/api/pc/profile` | GET | `?id=` | the profile |
| `/api/pc/profile` | POST | `{action: new, import, use, rename, saves, share, save, delete; id, name, saves, file, selection}` | the profile, the shared file, or `{deleted}` |
| `/api/pc/launch` | POST | `{selection?}` | `{ok, job, command, switches}` or `{ok: false, reasons}` |
| `/api/pc/last` | GET | `?profile=` | `{profile, switches {name: value} or null, when, job {status, ended, title} or null}` |
| `/api/pc/switches` | GET | | `{available, switches {name: {name, default, fixed, class}}}` |
| `/api/pc/config` | GET | | `{files {settings, input}, exists, video {}, window {}, audio {}, input {keyboard, gamepad, options}, rows [{key, kind, min, max, choices, default}]}` |
| `/api/pc/config` | POST | `{"section.key": value, ...}` (sections video, window, audio, keyboard, gamepad, options) | `{ok, written}`. A key not in `rows`, or a value out of range: 409. Refused while a job runs (the game writes the file as it closes) |
| `/api/pc/log` | GET | `?file=&lines=` | `{folder, files [{name, bytes, modified}], job_log_file, file? {name, lines}}` |
| `/api/pc/quit` | POST | | `{}`. Refused while a job runs. It writes the direct start (sf3pc.ini), then ends the server |

`/api/pc/config` today keeps pcapp's own list of rows. In phase 2 it reads and writes by the decomp's
`data/config_rows.json` (config-page-1): every row with a `pc_key`, mapped by `pc_values` and `pc_scale`. A `pc_values`
entry `"@key"` means that key's value: crt's on value is `"@video.crt_level"`. The rows file is then the one list, and the Text Font row (FT1: the PC's default
is style (d)) comes with it. Nothing calls the route yet, so the change will be announced, not versioned.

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

- **The builder's `app_paths.DATA_DIR`:** the bundle sets `SF3SYNC_BUILDER_DATA` to its own `data\`. It holds:
  - the builder's `settings.json` (the Saturn's discs, output folder, emulator; `show_developer`);
  - `mods\` and `art\`;
  - pcapp's `pcapp.json`: `{format: 1, install, selection}`, which is:
    - the install the app uses;
    - the PC selection kept before the first install.
- **Once installed:** the PC's profiles, `launcher.json` and `launch\` are in `INSTALL\launcher`, as today's launcher keeps them. A portable install moves with its profiles.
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
- **Not in `own`:** setup's `ui.*` and `msg.*` keys, which do clash. Phase 2 renames them when the Install panel takes them over.
- **The builder's `/api/wording` answer** (one-app-1a): the builder's map with `own` merged in, and `over` as a top-level
  `over` object. The page applies `over` only while `platform` is `pc`, so `t()` switches with no second call.
