"""The SOUNDS screen's API: every request under /api/create/sounds/ (createapi.py hands them over).

GET   sounds/catalog                         the groups, the archives, whether vgmstream is there
GET   sounds/list?group=&q=&offset=          a group's sound files (banks, reactions, crowd, other)
GET   sounds/archive?path=&folder=&q=&offset=   an archive folder's sub-folders and samples, or a search in it
GET   sounds/info?id=                        one sound: what the inspector shows, and the Saving-to mod
POST  sounds/play {id, mine}                 starts (or joins) making its WAV; the job's status
GET   sounds/job?id=                         a job's status
GET   sounds/wav?id=&mine=                   the WAV (audio/wav; 404 until it is made)
POST  sounds/export {id, what: "wav"|"original", mine}   a copy in the exports folder (a WAV not made yet: a job)
POST  sounds/replace {id, upload}            the uploaded WAV as the Saving-to mod's copy of a stream (.XVAG)
POST  sounds/put-back {id}                   takes the mod's copy out
GET   sounds/bank?id=                        a sound bank's sounds (name, codec, channels, whether it can be replaced,
                                             the Saving-to mod's file for it)
POST  sounds/bank-replace {id, sound, upload}  the uploaded WAV as the Saving-to mod's sound `sound` (a name or "#<n>")
                                             of bank `id`: sounds/<bank>/<name>.wav, put in the bank at Play
POST  sounds/bank-put-back {id, sound}       takes the mod's sound out

"mine" means the Saving-to mod's copy instead of the game's. Replacing makes the new file first (the worker, into the
cache), so a WAV that is refused or fails to convert makes no "My Sounds" mod and changes no mod.
"""
from pathlib import Path

from . import sounds


def _decoder(app) -> sounds.Decoder:
    dec = getattr(app, "_create_sounds", None)
    if dec is None:
        dec = app._create_sounds = sounds.Decoder()
    return dec


def _int(value, default=0):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _mine_root(create, app, mine):
    """The Saving-to mod's romfs folder when `mine` asks for the mod's copy, else None."""
    if not mine or mine in ("0", "false"):
        return None
    t = create._peek(app, "sounds")
    if t is None:
        raise sounds.SoundError("You have no mod with sounds yet.", 404)
    return t.romfs


def get(handler, path, query):
    from . import createapi as create
    app = handler.app
    s = app.settings
    q = lambda key, default=None: query.get(key, [default])[0]   # noqa: E731
    if path == "sounds/catalog":
        return sounds.catalog(s)
    if path == "sounds/list":
        return sounds.listing(s, q("group", ""), q("q", ""), _int(q("offset")))
    if path == "sounds/archive":
        return sounds.archive(s, q("path"), q("folder", ""), q("q", ""), _int(q("offset")))
    if path == "sounds/info":
        t = create._peek(app, "sounds")
        out = sounds.info(s, q("id"), t.romfs if t else None)
        out["saving"] = create._saving_info(app, "sounds")["target"]
        return out
    if path == "sounds/job":
        return _decoder(app).status(q("id", ""))
    if path == "sounds/bank":
        t = create._peek(app, "sounds")
        out = sounds.bank_waves(s, q("id"), Path(t.folder) / "sounds" if t else None)
        out["saving"] = create._saving_info(app, "sounds")["target"]
        return out
    if path == "sounds/wav":
        wav_path = _decoder(app).wav_path(s, q("id"), _mine_root(create, app, q("mine")))
        if wav_path is None:
            raise sounds.SoundError("That sound is not ready yet.", 404)
        return handler._file(wav_path, "audio/wav", {"Cache-Control": "no-cache"})
    raise create.CreateError(f"no such endpoint: GET {create.PREFIX}{path}", 404)


def post(handler, path, body):
    from . import createapi as create
    app = handler.app
    s = app.settings
    if path == "sounds/play":
        return _decoder(app).play(s, body.get("id"), _mine_root(create, app, body.get("mine")))
    if path == "sounds/export":
        what = body.get("what")
        if what == "wav":
            return sounds.export_wav(s, _decoder(app), body.get("id"), _mine_root(create, app, body.get("mine")))
        if what == "original":
            out = sounds.export_original(s, body.get("id"))
            return {"saved_to": str(out), "folder": str(out.parent)}
        raise sounds.SoundError('Export "wav" or "original".')
    if path == "sounds/replace":
        create._not_busy(app, "change a mod")
        upload = create._take_upload(app, body.get("upload"))
        sid = body.get("id")
        try:
            made = sounds.make_replacement(s, sid, upload)  # every refusal happens here: no mod made yet
        except BaseException:
            upload.unlink(missing_ok=True)                  # a refused WAV is not kept
            raise
        rel = sounds.resolve(s, sid).rel
        try:
            create._not_busy(app, "change a mod")           # Play may have started while the WAV was converted
            out = create._write_into(app, "sounds", lambda t: sounds.put_replacement(s, t.romfs, sid, made["file"])
                                     and None)
        finally:
            Path(made["file"]).unlink(missing_ok=True)
            upload.unlink(missing_ok=True)
        return dict(out, saved=f"romfs/{rel}", note=made["note"], seconds=made["seconds"])
    if path == "sounds/bank-replace":
        create._not_busy(app, "change a mod")
        upload = create._take_upload(app, body.get("upload"))
        try:
            made = sounds.make_bank_replacement(s, body.get("id"), body.get("sound"), upload)   # every refusal here
        except BaseException:
            upload.unlink(missing_ok=True)
            raise
        try:
            create._not_busy(app, "change a mod")
            out = create._write_into(app, "sounds",
                                     lambda t: sounds.put_bank_replacement(Path(t.folder) / "sounds", made) and None)
        finally:
            Path(made["file"]).unlink(missing_ok=True)
            upload.unlink(missing_ok=True)
        return dict(out, saved=f"sounds/{made['bank']}/{made['name']}", note=made["note"], seconds=made["seconds"])
    if path == "sounds/bank-put-back":
        create._not_busy(app, "change a mod")
        t = create._peek(app, "sounds")
        removed = bool(t) and sounds.put_back_bank_sound(s, Path(t.folder) / "sounds", body.get("id"),
                                                         body.get("sound"))
        if t:
            app.refresh_in_background()
        return {"removed": removed, "mod": t.name if t else None}
    if path == "sounds/put-back":
        create._not_busy(app, "change a mod")
        t = create._peek(app, "sounds")
        removed = bool(t) and sounds.put_back(s, t.romfs, body.get("id"))
        if t:
            app.refresh_in_background()
        return {"removed": removed, "mod": t.name if t else None}
    raise create.CreateError(f"no such endpoint: POST {create.PREFIX}{path}", 404)
